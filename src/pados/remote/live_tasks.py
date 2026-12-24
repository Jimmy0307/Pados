# SPDX-License-Identifier: AGPL-3.0-only
"""What became of a task that was sent from the Remote console, read from the operational database.

PROJECTION ONLY. Every value here is a stored one; what is not stored is left out, never filled with a text that looks
as if it had been read. The rows hold ids, closed codes, times and digests. They hold no path and no content of a file.
Every text here is what is stored, with its frozen levels beside it; whether a text leaves is decided once, for all of
them, in ``disclosure.shown``.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.orm import Session

from pados.execution.context import redact
from pados.remote.disclosure import FROZEN
from pados.remote.loop_control import FINISHED, LOOP_PREFIX, controls_for
from pados.work_kinds import registry
from pados.work_management import request_runs
from pados.work_management.common import rows

PER_RUN = 40  # jobs, files of a job and receipts of a run that are listed; ``more_not_listed`` says when there are more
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
    SELECT * FROM (SELECT i.loop_id::text AS loop_id, j.id::text AS job_id, s.title AS step, j.worker_id, j.worker_type,
           j.capability_id AS capability, j.status, j.error_code, j.queued_at, j.started_at, j.completed_at,
           row_number() OVER (PARTITION BY i.loop_id ORDER BY i.iteration_number) AS place
    FROM task_loop_iterations i JOIN worker_jobs j ON j.id = i.job_id LEFT JOIN task_plan_steps s ON s.id = i.step_id
    WHERE i.loop_id = ANY(CAST(:ids AS uuid[]))) x WHERE place <= :limit ORDER BY loop_id, place"""
_OUTPUTS = """
    SELECT * FROM (SELECT f.*, row_number() OVER (PARTITION BY job_id ORDER BY name) AS place FROM (
      SELECT DISTINCT ON (job_id, artifact_type) job_id::text AS job_id, substr(artifact_type, 8) AS name,
           lower(sha256) AS sha256
    FROM worker_job_artifacts WHERE artifact_type LIKE 'output:%' AND job_id = ANY(CAST(:ids AS uuid[]))
    ORDER BY job_id, artifact_type, created_at DESC, id DESC) f) x WHERE place <= :limit ORDER BY job_id, place"""
_RECEIPTS = """
    SELECT * FROM (SELECT loop_id::text AS loop_id, payload_json->'execution_receipt'->>'receipt_id' AS receipt_id,
           row_number() OVER (PARTITION BY loop_id ORDER BY sequence_number) AS place
    FROM task_loop_events WHERE event_type = 'CAPABILITY_RESULT_NORMALIZED' AND loop_id = ANY(CAST(:ids AS uuid[]))
      AND payload_json->'execution_receipt'->>'receipt_id' IS NOT NULL) x
    WHERE place <= :limit ORDER BY loop_id, place"""
_RUNS = """
    SELECT l.id::text AS id, l.project_id::text AS project_id, l.status, l.started_at, l.created_at, l.completed_at,
           COALESCE(r.title, g.objective) AS title, r.body
    FROM task_loops l LEFT JOIN task_goals g ON g.id = l.task_goal_id
    LEFT JOIN control_work_requests r ON r.id = l.request_id
    WHERE l.project_id::text = ANY(:projects) AND (CAST(:loop AS uuid) IS NULL OR l.id = CAST(:loop AS uuid))
      AND (CAST(:loop AS uuid) IS NOT NULL
           OR NOT EXISTS (SELECT 1 FROM result_acceptance_candidates c WHERE c.loop_id = l.id))
    ORDER BY l.created_at DESC, l.id DESC LIMIT :limit"""


def words(value: object, limit: int = 200) -> str | None:
    """Stored text without keys and paths of a credential, cut to ``limit``. Whether it leaves: ``disclosure.shown``."""
    if not value:
        return None
    cleaned = redact(str(value))
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 3] + "..."


def frozen_level(body: object) -> list[str]:
    """The level a request was made under, from its envelope; "unreadable" closes the row."""
    if body is None:
        return []
    try:
        envelope = json.loads(str(body)).get("task_envelope")
    except (AttributeError, ValueError):
        return ["unreadable"]
    return [str(envelope.get("classification"))] if isinstance(envelope, dict) else []


def _time(value: Any) -> str | None:
    return None if value is None else str(value.isoformat())


def run_row(row: Mapping[str, Any]) -> dict[str, Any]:
    status = str(row["status"])
    return {
        "run_id": f"{LOOP_PREFIX}{row['id']}", "kind": "TASK_LOOP", "project_id": row["project_id"],
        "goal": words(row["title"]), FROZEN: frozen_level(row["body"]), "status": status, "progress_status": status,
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
        out[str(row[key])].append({name: value for name, value in row.items() if name not in {key, "place"}})
    return out


def _job(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**row, "step": words(row["step"]), **{key: _time(row[key]) for key in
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


def progress(session: Session, receipts: Mapping[str, str | None],
             found: tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """For every sent request: its stage, kind of work, jobs, output files and receipts.

    ``receipts``: accepted candidate id to the receipt of its commit."""
    active, loops = found
    ids = [str(row["id"]) for row in loops.values()]
    approvals = {row["request_id"]: row for row in rows(session, _APPROVALS, {
        "ids": [str(row["id"]) for row in active.values()]})}
    jobs = _grouped(rows(session, _JOBS, {"ids": ids, "limit": PER_RUN + 1}), "loop_id")
    files = _grouped(rows(session, _OUTPUTS, {"ids": [str(job["job_id"]) for group in jobs.values() for job in group],
                                              "limit": PER_RUN + 1}), "job_id")
    steps = _grouped(rows(session, _RECEIPTS, {"ids": ids, "limit": PER_RUN + 1}), "loop_id")
    out: dict[str, dict[str, Any]] = {}
    for sent, row in active.items():
        loop = loops.get(str(row["id"]))
        kind, mine = _kind(str(row["body"])), jobs.get(str(loop["id"]), []) if loop else []
        candidate = str(loop["candidate_id"]) if loop and loop["candidate_id"] else None
        commit = receipts.get(candidate or "")
        outputs = {str(job["job_id"]): files.get(str(job["job_id"]), []) for job in mine[:PER_RUN]}
        made = [] if loop is None else steps.get(str(loop["id"]), [])
        out[sent] = {
            "stage": stage(str(row["sent_status"]), approvals.get(str(row["id"])), loop, runnable=kind is not None,
                           committed=candidate in receipts),
            "work_kind": kind, "run_id": candidate or (f"{LOOP_PREFIX}{loop['id']}" if loop else None),
            FROZEN: frozen_level(row["body"]),
            "assignments": [_job(job) for job in mine[:PER_RUN]],
            "artifacts": [{**item, "name": words(item["name"])} for group in outputs.values() for item in group[:PER_RUN]],
            "receipts": [*made[:PER_RUN], *([{"receipt_id": commit}] if commit else [])],
            "more_not_listed": any(len(group) > PER_RUN for group in (mine, made, *outputs.values()))}
    return out
