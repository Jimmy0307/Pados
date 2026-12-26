# SPDX-License-Identifier: AGPL-3.0-only
"""Every decision that waits for a person, in one list, each with its evidence and the place where it is decided.

``where`` never offers a weaker way than the one the decision has today:

* CONTROL_CENTER  a work approval; the existing approve, revise and reject routes
* SECURITY_KEY    a verified result; only a fresh WebAuthn step-up decides it, the control API refuses
* MEMORY_PAGE     a proposed project decision; the memory page answers it with the control token (``memory_id``)
* TERMINAL        a factory Decision Request; a person answers at a terminal (``commands``)
* RECOVERY        a run that stopped and needs a direction (recovery page)
* REQUEST_PAGE    a task from the phone that still needs its kind of work (``remote_drafts``)
* NO_PAGE         a gate of the project-goal engine (``ProjectControllerService``), which no page, route or command starts and
                  whose gates nothing answers. If one exists it is shown as a record, and not counted as a decision for the person
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from pados.compute_node.approval_notice import shown_summary
from pados.execution.context import redact
from pados.work_kinds.registry import labelled
from pados.work_management.common import ARCHIVED_PROJECT, rows
from pados.work_management.factory_view import list_factory_runs
from pados.work_management.recovery import recovery_items
from pados.work_management.remote_drafts import OPEN, waiting

_LIMIT = 200
_APPROVALS = """
    SELECT a.id::text AS id, a.version, a.project_id::text AS project_id, p.name AS project_name, a.subject_kind,
           a.subject_json, a.proposal_summary, a.created_at, r.id::text AS request_id, r.title AS request_title, r.body AS request_body,
           pl.id::text AS plan_id, pl.project_goal_id::text AS goal_id, pl.task_graph, sc.schedule
    FROM control_approvals a JOIN projects p ON p.id = a.project_id
    LEFT JOIN control_work_requests r ON r.id::text = a.subject_json->>'request_id'
    LEFT JOIN LATERAL (SELECT * FROM project_plans WHERE task_graph->>'approval_id' = a.id::text LIMIT 1) pl ON true
    LEFT JOIN LATERAL (
      SELECT jsonb_build_object('id', s.id, 'title', s.title, 'document_version', x.document_version,
               'closes_at', x.created_at + s.wait_hours * interval '1 hour') AS schedule
      FROM work_schedule_runs x JOIN work_schedules s ON s.id = x.schedule_id
      WHERE x.request_id = r.id AND x.state = 'ASKED' LIMIT 1) sc ON true
    WHERE a.status = 'PENDING' AND (CAST(:project AS uuid) IS NULL OR a.project_id = CAST(:project AS uuid))
    ORDER BY a.created_at LIMIT :limit"""
_CANDIDATES = """
    SELECT c.approval_id::text AS approval_id, c.candidate_id, c.loop_id::text AS loop_id, c.verification_status,
           c.candidate_digest, r.title AS request_title
    FROM result_acceptance_candidates c LEFT JOIN control_work_requests r ON r.id = c.request_id
    WHERE c.approval_id IN (SELECT id FROM control_approvals WHERE status = 'PENDING')"""
_GATES = """
    SELECT g.id::text AS id, g.project_id::text AS project_id, p.name AS project_name, g.required_action AS question,
           g.gate_type AS detail, g.requested_at AS created_at, g.project_goal_id::text AS goal_id
    FROM project_human_gates g JOIN projects p ON p.id = g.project_id
    WHERE g.status IN ('OPEN', 'PENDING_APPROVAL')
      AND (CAST(:project AS uuid) IS NULL OR g.project_id = CAST(:project AS uuid))
    ORDER BY created_at LIMIT :limit"""
# The ledger only grows: a proposal is answered by a later decision that supersedes it.
_PROPOSALS = """
    SELECT d.id::text AS id, d.project_id::text AS project_id, p.name AS project_name, d.question, d.decision,
           d.rationale, d.created_at, (SELECT m.id::text FROM memory_records m WHERE m.project_id = d.project_id
             AND m.source_uri = 'decision:' || d.id::text ORDER BY m.created_at DESC, m.id LIMIT 1) AS memory_id
    FROM memory_decisions d JOIN projects p ON p.id = d.project_id
    WHERE d.status = 'PROPOSED' AND (CAST(:project AS uuid) IS NULL OR d.project_id = CAST(:project AS uuid))
      AND NOT EXISTS (SELECT 1 FROM memory_decisions later WHERE later.supersedes_decision_id = d.id)
    ORDER BY d.created_at LIMIT :limit"""


def _request_text(body: object) -> str | None:
    """The person's own text; a body that is not a captured request is shown as it is."""
    if body is None:
        return None
    try:
        parsed = json.loads(str(body))
    except ValueError:
        parsed = None
    text = parsed.get("request_text") if isinstance(parsed, dict) else str(body)
    return redact(str(text or ""))[:2000]


def _approval(row: dict[str, Any], candidates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    base = {"id": f"approval:{row['id']}", "project_id": row["project_id"], "project_name": row["project_name"],
            "created_at": row["created_at"], "approval_id": row["id"], "goal_id": row["goal_id"],
            "request_id": row["request_id"]}
    result = candidates.get(row["id"])
    if result is not None:
        return {**base, "kind": "RESULT", "where": "SECURITY_KEY",
                "title": str(result.get("request_title") or row["proposal_summary"])[:300],
                "evidence": {key: result[key] for key in ("candidate_id", "loop_id", "verification_status",
                                                          "candidate_digest")}}
    subject = row["subject_json"] if isinstance(row["subject_json"], dict) else {}
    plan = row["task_graph"] if isinstance(row["task_graph"], dict) else {}
    return {**base, "kind": "PLAN" if row["plan_id"] else "APPROVAL", "where": "CONTROL_CENTER",
            "version": int(row["version"]), "title": str(row["request_title"] or row["proposal_summary"])[:300],
            "evidence": {"summary": shown_summary(str(row["proposal_summary"])),
                         "request_text": redact(str(plan["text"])) if plan.get("text") else _request_text(row["request_body"]),
                         "routes_work": row["subject_kind"] == "WORK_ROUTE",
                         "worker_types": subject.get("actor", {}).get("worker_types", []),
                         "operations": subject.get("operations", []), "steps": labelled(plan.get("steps", [])),
                         "left_out": plan.get("left_out", []), "plan_id": row["plan_id"],
                         "schedule": row["schedule"]}}


def _factory(found: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"id": f"factory:{run['id']}:{item['decision_id']}", "kind": "FACTORY", "where": "TERMINAL",
             "project_id": None, "project_name": run.get("repository"), "goal_id": None, "approval_id": None,
             "created_at": run["last_activity_at"], "title": item["question"], "commands": item["commands"],
             "evidence": {"run_id": run["id"], "goal": run["goal"], "task_id": item["task_id"], "kind": item["kind"],
                          "branch": item["branch"], "started_from": run["started_from"],
                          "problem": next((task["problem"] for task in run["tasks"]
                                           if task["task_id"] == item["task_id"]), None)}}
            for run in found["runs"] for item in run["decisions"]]


def _recovery(item: dict[str, Any]) -> dict[str, Any]:
    return {"id": f"run:{item['id']}", "kind": "RECOVERY", "where": "RECOVERY", "project_id": item["project_id"],
            "project_name": item["project_name"], "goal_id": item["goal_id"], "approval_id": None,
            "request_id": item["request_id"], "created_at": item["last_activity_at"], "title": item["objective"],
            "evidence": {"loop_id": item["id"], "status": item["status"], "code": item["code"],
                         "reason": item["reason"], "step": item["step"]}}


def _proposal(row: dict[str, Any]) -> dict[str, Any]:
    command = f"pados memory decision-answer --decision-id {row['id']} --rationale \"...\""
    # Every way to write a proposal also writes its memory record; the command is only for a record that lost it.
    where = {"where": "MEMORY_PAGE", "memory_id": row["memory_id"]} if row["memory_id"] else {
        "where": "TERMINAL", "commands": [f"{command} --approve", f"{command} --reject"]}
    return {"id": f"proposal:{row['id']}", "kind": "PROJECT", **where, "project_id": row["project_id"],
            "project_name": row["project_name"], "goal_id": None, "approval_id": None, "created_at": row["created_at"],
            "title": redact(str(row["question"]))[:500],
            "evidence": {"proposal": redact(str(row["decision"]))[:2000], "reason": redact(str(row["rationale"]))[:2000]}}


def decision_queue(session: Session, factory: Path | None, project_id: str | None = None) -> dict[str, Any]:
    values = {"project": project_id, "limit": _LIMIT}
    candidates = {row["approval_id"]: row for row in rows(session, _CANDIDATES, {})}
    approvals = rows(session, _APPROVALS, values)
    items = [_approval(row, candidates) for row in approvals]
    factory_runs = list_factory_runs(factory if project_id is None else None)  # they belong to no PADOS project
    items += _factory(factory_runs)
    stopped = recovery_items(session, None, project_id)
    items += [_recovery(item) for item in stopped["items"]
              if item["kind"] == "LOOP" and item["status"] in {"WAITING_HUMAN", "PAUSED", "FAILED_RECOVERABLE"}]
    drafts = waiting(rows(session, OPEN, {**values, "archived": ARCHIVED_PROJECT}))
    items += drafts
    gates = rows(session, _GATES, values)
    items += [{"id": f"gate:{row['id']}", "kind": "PROJECT", "where": "NO_PAGE", "project_id": row["project_id"],
               "project_name": row["project_name"], "goal_id": row["goal_id"], "approval_id": None,
               "created_at": row["created_at"], "title": redact(str(row["question"]))[:500],
               "evidence": {"detail": row["detail"]}} for row in gates]
    proposals = rows(session, _PROPOSALS, values)
    items += [_proposal(row) for row in proposals]
    return {"projection": "pados.work.decisions.v1", "authority": "PROJECTION_ONLY", "items": items,
            "truncated": max(len(approvals), len(drafts), len(gates), len(proposals)) >= _LIMIT
            or bool(factory_runs["truncated"]) or stopped["open_left_out"]["loops"]}
