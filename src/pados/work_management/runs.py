# SPDX-License-Identifier: AGPL-3.0-only
"""Live runs for the monitor: TaskLoops with their current step and worker jobs outside a loop. PROJECTION ONLY.

Every number is read from rows the execution wrote. Elapsed time and silence are measured with the database clock.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from pados.execution.context import redact
from pados.work_management.actions import TERMINAL, cause_code, job_actions, loop_actions
from pados.work_management.common import rows

RUNS_MAX = 100
STARTED_BY = "control-api"  # the owner the start route records; ``pados.step_driver`` steps only these
SILENT_SECONDS = 600  # twice the loop lease: whoever stepped it is gone

_LOOPS = """
    SELECT l.id::text AS id, l.project_id::text AS project_id, p.name AS project_name, g.objective, l.status,
           l.current_iteration, l.max_iterations, l.created_at, l.started_at, l.completed_at,
           l.final_result->>'reason' AS final_reason, l.request_id::text AS request_id,
           EXTRACT(EPOCH FROM (COALESCE(l.completed_at, now()) - l.started_at))::bigint AS elapsed_seconds,
           a.last_activity_at, EXTRACT(EPOCH FROM (now() - a.last_activity_at))::bigint AS silent_seconds,
           i.decision_reason, i.iteration_status, i.job_id, i.job_status, i.job_error, i.worker_type,
           s.steps_total, s.steps_passed, c.sequence AS step_sequence, c.title AS step_title, c.status AS step_status,
           EXISTS (SELECT 1 FROM task_loop_iterations o JOIN worker_job_artifacts f ON f.job_id = o.job_id
                   WHERE o.loop_id = l.id AND f.artifact_type LIKE 'output:%') AS has_files,
           l.request_id::text AS request_id, pg.goal_id, (SELECT payload_json->>'owner' FROM task_loop_events WHERE loop_id = l.id
             AND event_type = 'LOOP_STARTED' ORDER BY sequence_number DESC LIMIT 1) AS started_by
    FROM task_loops l
    JOIN projects p ON p.id = l.project_id
    JOIN task_goals g ON g.id = l.task_goal_id
    LEFT JOIN LATERAL (
      SELECT i.decision_reason, i.status AS iteration_status, i.step_id, i.job_id::text AS job_id,
             j.status AS job_status, j.error_code AS job_error, j.worker_type
      FROM task_loop_iterations i LEFT JOIN worker_jobs j ON j.id = i.job_id
      WHERE i.loop_id = l.id ORDER BY i.iteration_number DESC LIMIT 1) i ON true
    LEFT JOIN LATERAL (
      SELECT count(*) AS steps_total, count(*) FILTER (WHERE status = 'PASSED') AS steps_passed
      FROM task_plan_steps WHERE task_plan_id = l.active_plan_id) s ON true
    LEFT JOIN LATERAL (
      SELECT sequence, title, status FROM task_plan_steps
      WHERE task_plan_id = l.active_plan_id AND status <> 'PASSED'
      ORDER BY (id = i.step_id) DESC NULLS LAST, sequence LIMIT 1) c ON true
    LEFT JOIN LATERAL (
      SELECT GREATEST((SELECT max(event_time) FROM task_loop_events WHERE loop_id = l.id),
                      (SELECT heartbeat_at FROM task_loop_leases WHERE loop_id = l.id), l.created_at)
             AS last_activity_at) a ON true
    LEFT JOIN LATERAL (
      SELECT project_goal_id::text AS goal_id FROM project_plans
      WHERE task_graph->>'request_id' = l.request_id::text ORDER BY created_at DESC LIMIT 1) pg ON true
    WHERE (CAST(:project AS uuid) IS NULL OR l.project_id = CAST(:project AS uuid))
    ORDER BY (l.status IN ('COMPLETED','PARTIALLY_COMPLETED','FAILED_TERMINAL','CANCELLED','TIMED_OUT')),
             a.last_activity_at DESC LIMIT :limit"""

_JOBS = """
    SELECT j.id::text AS id, j.request_id::text AS request_id, j.project_id::text AS project_id, p.name AS project_name, r.title AS objective, j.status,
           j.capability_id, j.worker_type, j.error_code, j.validation_status, j.queued_at AS created_at, j.started_at,
           j.completed_at, j.timeout_seconds,
           EXTRACT(EPOCH FROM (COALESCE(j.completed_at, now()) - COALESCE(j.started_at, j.queued_at)))::bigint
             AS elapsed_seconds,
           COALESCE((SELECT max(event_time) FROM worker_job_events WHERE job_id = j.id), j.queued_at)
             AS last_activity_at,
           (j.completed_at IS NULL AND now() > j.queued_at + j.timeout_seconds * interval '1 second') AS overdue
    FROM worker_jobs j JOIN projects p ON p.id = j.project_id JOIN control_work_requests r ON r.id = j.request_id
    WHERE NOT EXISTS (SELECT 1 FROM task_loop_iterations i WHERE i.job_id = j.id)
      AND (CAST(:project AS uuid) IS NULL OR j.project_id = CAST(:project AS uuid))
    ORDER BY (j.completed_at IS NOT NULL), j.queued_at DESC LIMIT :limit"""


def _reason(row: dict[str, Any]) -> str | None:
    value = row["final_reason"] or row["decision_reason"]
    return redact(str(value))[:300] if value else None


def _driving(row: dict[str, Any], driver: dict[str, Any] | None) -> dict[str, Any] | None:
    """What this server's step driver does with a running loop; None when somebody else has to step it."""
    if driver is None or not driver["drives"] or row["status"] != "RUNNING" \
            or row.get("started_by") not in {None, STARTED_BY}:
        return None
    known = next((item for item in driver["loops"] if item["loop_id"] == str(row["id"])), None)
    return {key: known[key] for key in ("state", "failures", "code")} if known \
        else {"state": "WAITING", "failures": 0, "code": None}


def loop_view(row: dict[str, Any], driver: dict[str, Any] | None = None) -> dict[str, Any]:
    status, driven = str(row["status"]), _driving(row, driver)
    stale = status == "RUNNING" and int(row["silent_seconds"] or 0) > SILENT_SECONDS
    troubled = status not in {"READY", "RUNNING", "VALIDATING", "COMPLETED", "CANCELLED"}
    reason = _reason(row) if troubled else None
    code = cause_code(status, reason, row["job_error"]) if troubled else ("RUN_IS_SILENT" if stale else None)
    actions = loop_actions(str(row["id"]), status, code=code or "", stale=stale,
                           files=bool(row["has_files"]))
    if driven is not None:  # the server steps it; a second stepper would only get in its way
        actions = [action for action in actions if action["id"] != "step"]
    step = None if row["step_sequence"] is None else {
        "sequence": row["step_sequence"], "title": row["step_title"], "status": row["step_status"]}
    keep = ("id", "project_id", "project_name", "objective", "status", "goal_id", "request_id", "current_iteration",
            "max_iterations", "steps_total", "steps_passed", "created_at", "started_at", "completed_at",
            "elapsed_seconds", "last_activity_at", "silent_seconds", "job_id", "job_status", "worker_type")
    return {"kind": "LOOP", **{key: row[key] for key in keep}, "step": step, "stale": stale,
            "finished": status in TERMINAL, "code": code, "reason": reason, "driven": driven, "actions": actions}


def job_view(row: dict[str, Any]) -> dict[str, Any]:
    status = str(row["status"])
    return {"kind": "JOB", **{key: value for key, value in row.items() if key not in {"error_code", "overdue"}},
            "step": None, "stale": bool(row["overdue"]), "finished": row["completed_at"] is not None,
            "code": row["error_code"] or ("JOB_DEADLINE_EXCEEDED" if row["overdue"] else None), "reason": None,
            "job_id": row["id"], "job_status": status, "actions": job_actions(str(row["id"]), status)}


def _open_left_out(shown: list[dict[str, Any]]) -> bool:
    """Whether some that have not ended may be missing. Ended ones come last, so if one is shown, no open one was cut."""
    return len(shown) >= RUNS_MAX and not shown[-1]["finished"]


def list_runs(session: Session, project_id: str | None = None, *,
              driver: dict[str, Any] | None = None) -> dict[str, Any]:
    """``driver`` is what this server's step driver says about itself (``pados.step_driver``)."""
    values = {"project": project_id, "limit": RUNS_MAX}
    loops = [loop_view(row, driver) for row in rows(session, _LOOPS, values)]
    jobs = [job_view(row) for row in rows(session, _JOBS, values)]
    return {"projection": "pados.work.runs.v1", "authority": "PROJECTION_ONLY",
            "loops": loops, "jobs": jobs, "driver": driver, "truncated": len(loops) >= RUNS_MAX or len(jobs) >= RUNS_MAX,
            "open_left_out": {"loops": _open_left_out(loops), "jobs": _open_left_out(jobs)},
            "silent_after_seconds": SILENT_SECONDS}
