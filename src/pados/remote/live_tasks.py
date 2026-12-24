# SPDX-License-Identifier: AGPL-3.0-only
"""What became of a task that was sent from the Remote console, read from the operational database.

PROJECTION ONLY. Every value here is a stored one; what is not stored is left out, never filled with a text that looks
as if it had been read. The rows hold ids, closed codes, times and digests. They hold no path and no content of a file.
Words that somebody wrote on the home computer (a run's objective, a step's title, a file's name) are withheld when the
project is classified above INTERNAL; the words of the sent task itself came from the phone and are shown.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification, parse_classification
from pados.execution.context import redact
from pados.remote.loop_control import FINISHED, LOOP_PREFIX, controls_for
from pados.work_kinds import registry
from pados.work_management import request_runs
from pados.work_management.common import rows

_PLAIN = frozenset({DataClassification.PUBLIC, DataClassification.INTERNAL})
_MAX_ROWS = 400
# The request that carries the work on: the newest one completed from the draft, or the sent request itself.
_ACTIVE = """
    SELECT r.id::text AS sent_id, a.id::text AS id, a.title, a.body, r.status AS sent_status
    FROM control_work_requests r JOIN LATERAL (
      SELECT x.* FROM control_work_requests x WHERE x.project_id = r.project_id
        AND (x.id = r.id OR x.idempotency_key LIKE 'remote-draft:' || r.id::text || ':%')
      ORDER BY (x.id <> r.id) DESC, x.created_at DESC, x.id DESC LIMIT 1) a ON true
    WHERE r.id = ANY(CAST(:ids AS uuid[]))"""
_APPROVALS = """
    SELECT DISTINCT ON (subject_json->>'request_id') subject_json->>'request_id' AS request_id, status,
           (expires_at IS NOT NULL AND expires_at <= now()) AS expired
    FROM control_approvals WHERE subject_kind = 'WORK_ROUTE' AND subject_json->>'request_id' = ANY(:ids)
    ORDER BY subject_json->>'request_id', (status IN ('PENDING','APPROVED')) DESC, created_at DESC, id DESC"""
_LOOPS = """
    SELECT DISTINCT ON (l.request_id) l.request_id::text AS request_id, l.id::text AS id, l.status, k.candidate_id,
           k.verification_status, d.decision
    FROM task_loops l
    LEFT JOIN LATERAL (SELECT * FROM result_acceptance_candidates c WHERE c.loop_id = l.id
                       ORDER BY c.created_at DESC LIMIT 1) k ON true
    LEFT JOIN result_acceptance_decisions d ON d.candidate_id = k.candidate_id
    WHERE l.request_id = ANY(CAST(:ids AS uuid[])) ORDER BY l.request_id, l.created_at DESC, l.id DESC"""
_JOBS = """
    SELECT i.loop_id::text AS loop_id, j.id::text AS job_id, s.title AS step, j.worker_id, j.worker_type,
           j.capability_id AS capability, j.status, j.error_code, j.queued_at, j.started_at, j.completed_at
    FROM task_loop_iterations i JOIN worker_jobs j ON j.id = i.job_id LEFT JOIN task_plan_steps s ON s.id = i.step_id
    WHERE i.loop_id = ANY(CAST(:ids AS uuid[])) ORDER BY i.loop_id, i.iteration_number LIMIT :limit"""
_OUTPUTS = """
    SELECT DISTINCT ON (job_id, artifact_type) job_id::text AS job_id, substr(artifact_type, 8) AS name,
           lower(sha256) AS sha256
    FROM worker_job_artifacts WHERE artifact_type LIKE 'output:%' AND job_id = ANY(CAST(:ids AS uuid[]))
    ORDER BY job_id, artifact_type, created_at DESC, id DESC LIMIT :limit"""
_RECEIPTS = """
    SELECT loop_id::text AS loop_id, payload_json->'execution_receipt'->>'receipt_id' AS receipt_id
    FROM task_loop_events WHERE event_type = 'CAPABILITY_RESULT_NORMALIZED' AND loop_id = ANY(CAST(:ids AS uuid[]))
      AND payload_json->'execution_receipt'->>'receipt_id' IS NOT NULL
    ORDER BY loop_id, sequence_number LIMIT :limit"""
_RUNS = """
    SELECT l.id::text AS id, l.project_id::text AS project_id, l.status, l.started_at, l.created_at, l.completed_at,
           COALESCE(r.title, g.objective) AS title, p.classification
    FROM task_loops l JOIN projects p ON p.id = l.project_id LEFT JOIN task_goals g ON g.id = l.task_goal_id
    LEFT JOIN control_work_requests r ON r.id = l.request_id
    WHERE l.project_id::text = ANY(:projects) AND (CAST(:loop AS uuid) IS NULL OR l.id = CAST(:loop AS uuid))
      AND (CAST(:loop AS uuid) IS NOT NULL
           OR NOT EXISTS (SELECT 1 FROM result_acceptance_candidates c WHERE c.loop_id = l.id))
    ORDER BY l.created_at DESC, l.id DESC LIMIT :limit"""


def shows_words(level: object) -> bool:
    try:
        return parse_classification(level) in _PLAIN
    except ValueError:
        return False


def words(value: object, level: object, limit: int = 200) -> str | None:
    """Text from the home computer, or None when the level of the project withholds it."""
    if not value or not shows_words(level):
        return None
    cleaned = redact(str(value))
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 3] + "..."


def _time(value: Any) -> str | None:
    return None if value is None else str(value.isoformat())


def run_row(row: Mapping[str, Any]) -> dict[str, Any]:
    status = str(row["status"])
    return {
        "run_id": f"{LOOP_PREFIX}{row['id']}", "kind": "TASK_LOOP", "project_id": row["project_id"],
        "goal": words(row["title"], row["classification"]), "status": status, "progress_status": status,
        "semantic_commit_status": None, "human_action_required": status == "WAITING_HUMAN",
        "started_at": _time(row["started_at"] or row["created_at"]),
        "finished_at": _time(row["completed_at"] or row["created_at"]) if status in FINISHED else None,
        "controls": controls_for(status)}


def runs(session: Session, project_ids: Sequence[str], limit: int) -> list[dict[str, Any]]:
    """Task loops that have no result candidate yet; one that has is shown by its candidate."""
    found = rows(session, _RUNS, {"projects": list(project_ids), "loop": None, "limit": limit})
    return [run_row(row) for row in found]


def run(session: Session, loop_id: str) -> dict[str, Any] | None:
    project = rows(session, "SELECT project_id::text AS id FROM task_loops WHERE id = CAST(:id AS uuid)", {"id": loop_id})
    if not project:
        return None
    return run_row(rows(session, _RUNS, {"projects": [project[0]["id"]], "loop": loop_id, "limit": 1})[0])


def stage(sent_status: str, approval: Mapping[str, Any] | None, loop: Mapping[str, Any] | None, *, runnable: bool,
          committed: bool) -> str:
    """One closed code for where the task stands. ``committed``: the acceptance is in the project state."""
    if loop is not None:
        if loop["candidate_id"] is None:
            return str(loop["status"])
        if loop["decision"] == "REJECT":
            return "RESULT_REJECTED"
        if loop["decision"] == "APPROVE":
            return "RESULT_ACCEPTED" if committed else "RESULT_NOT_COMMITTED"
        return "RESULT_WAITING" if loop["verification_status"] == "PASSED" else "VERIFICATION_FAILED"
    if sent_status == "CANCELLED":
        return "DISMISSED"
    if approval is None:
        return "WAITING_APPROVAL" if runnable else "DRAFT"
    if approval["status"] in {"PENDING", "APPROVED"} and approval["expired"]:
        return "APPROVAL_EXPIRED"
    return {"PENDING": "WAITING_APPROVAL", "APPROVED": "APPROVED"}.get(str(approval["status"]), "REFUSED")


def _grouped(found: Sequence[dict[str, Any]], key: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in found:
        out[str(row[key])].append({name: value for name, value in row.items() if name != key})
    return out


def _job(row: Mapping[str, Any], level: object) -> dict[str, Any]:
    return {**row, "step": words(row["step"], level), **{key: _time(row[key]) for key in
                                                         ("queued_at", "started_at", "completed_at")}}


def _kind(body: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(body)
    except ValueError:
        return None
    kind = registry.work_kind(request_runs.kind_id(parsed) or "") if isinstance(parsed, dict) else None
    return None if kind is None else {"id": kind.kind_id, "label": {"en": kind.label.en, "zh-TW": kind.label.zh}}


def loops_of(session: Session, request_ids: Sequence[str]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """The active request of every sent one, and the newest loop of every active request."""
    active = {str(row["sent_id"]): row for row in rows(session, _ACTIVE, {"ids": list(request_ids)})}
    found = rows(session, _LOOPS, {"ids": [str(row["id"]) for row in active.values()]})
    return active, {str(row["request_id"]): row for row in found}


def progress(session: Session, levels: Mapping[str, str], receipts: Mapping[str, str | None],
             found: tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """For every sent request: its stage, kind of work, jobs, output files and receipts.

    ``levels``: request id to classification. ``receipts``: accepted candidate id to the receipt of its commit."""
    active, loops = found
    ids = [str(row["id"]) for row in loops.values()]
    approvals = {row["request_id"]: row for row in rows(session, _APPROVALS, {
        "ids": [str(row["id"]) for row in active.values()]})}
    jobs = _grouped(rows(session, _JOBS, {"ids": ids, "limit": _MAX_ROWS}), "loop_id")
    files = _grouped(rows(session, _OUTPUTS, {"ids": [str(job["job_id"]) for group in jobs.values() for job in group],
                                              "limit": _MAX_ROWS}), "job_id")
    steps = _grouped(rows(session, _RECEIPTS, {"ids": ids, "limit": _MAX_ROWS}), "loop_id")
    out: dict[str, dict[str, Any]] = {}
    for sent, row in active.items():
        loop, level = loops.get(str(row["id"])), levels.get(sent)
        kind, mine = _kind(str(row["body"])), jobs.get(str(loop["id"]), []) if loop else []
        candidate = str(loop["candidate_id"]) if loop and loop["candidate_id"] else None
        commit = receipts.get(candidate or "")
        out[sent] = {
            "stage": stage(str(row["sent_status"]), approvals.get(str(row["id"])), loop, runnable=kind is not None,
                           committed=candidate in receipts),
            "work_kind": kind, "run_id": candidate or (f"{LOOP_PREFIX}{loop['id']}" if loop else None),
            "assignments": [_job(job, level) for job in mine],
            "artifacts": [{**item, "name": words(item["name"], level)} for job in mine
                          for item in files.get(str(job["job_id"]), [])],
            "receipts": [*([] if loop is None else steps.get(str(loop["id"]), [])),
                         *([{"receipt_id": commit}] if commit else [])]}
    return out
