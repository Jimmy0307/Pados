# SPDX-License-Identifier: AGPL-3.0-only
"""What a remote task becomes at home, and what the remote console may see of it.

A task sent from a phone is kept as a work request (as before) and, next to it, as a DRAFT goal. A draft runs nothing:
the owner reads it at the home computer, edits it, confirms it, adds tasks and approves a plan there. The console then
sees which worker did what, with ids, kinds and digests; never a result text, a file path or a prompt.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from pados.loop import service as loop_service
from pados.remote.intent import RemoteIntentEnvelope, RemoteIntentType
from pados.remote.jobs import ExecutionBackend
from pados.step_driver.run_watch import cancel_run
from pados.work_management.common import WorkRefused
from pados.work_management.goals import GoalCreate, create_goal

LOOP_PREFIX = "loop:"
OBJECTIVE_LIMIT = 500
TO_BE_DECIDED = "(remote draft) To be written at the home computer before this goal is confirmed"
_MAX_JOBS = 20
_MAX_LOOPS = 50
_STOPPED = frozenset({"PAUSED", "WAITING_HUMAN", "FAILED_RECOVERABLE", "PARTIALLY_COMPLETED"})
_FAILED = frozenset({"FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"})
_TERMINAL = _FAILED | {"COMPLETED", "PARTIALLY_COMPLETED"}
_LINEAGE = """
    WITH RECURSIVE lineage(id) AS (
        SELECT id FROM project_goals WHERE project_id = CAST(:project AS uuid) AND idempotency_key = :key
        UNION ALL SELECT g.id FROM project_goals g JOIN lineage l ON g.supersedes_goal_id = l.id)"""


def goal_key(intent_id: str) -> str:
    return f"remote-goal:{intent_id}"[:100]


def draft_goal(session: Session, envelope: RemoteIntentEnvelope) -> None:
    """The remote words as a DRAFT goal, once per intent. Text that a goal cannot hold stays in the work request."""
    words = " ".join((envelope.human_message or "").split())
    if envelope.intent_type is not RemoteIntentType.START_TASK or not words:
        return
    key = goal_key(envelope.intent_id)
    known = session.execute(text("SELECT 1 FROM project_goals WHERE project_id = CAST(:project AS uuid) "
                                 "AND idempotency_key = :key"), {"project": envelope.project_id, "key": key}).first()
    if known is not None:
        return  # a repeated delivery; the owner may have edited the draft since
    objective = words if len(words) <= OBJECTIVE_LIMIT else words[:OBJECTIVE_LIMIT - 3] + "..."
    try:
        create_goal(session, envelope.project_id, GoalCreate(
            objective=objective, desired_outcomes=[TO_BE_DECIDED], success_criteria=[TO_BE_DECIDED],
            idempotency_key=key))
    except WorkRefused:
        return


def task_progress(session: Session, *, project_id: str, request_id: str, intent_id: str) -> dict[str, Any]:
    """The work done for one remote task: by its own request, or by a plan of the goal it became."""
    values = {"project": project_id, "key": goal_key(intent_id), "request": request_id, "limit": _MAX_JOBS}
    status = session.execute(text(
        f"{_LINEAGE} SELECT g.status FROM project_goals g JOIN lineage l ON l.id = g.id "  # noqa: S608 - fixed text
        "ORDER BY g.version DESC LIMIT 1"), values).scalar_one_or_none()
    jobs = session.execute(text(f"""{_LINEAGE}, requests(id) AS (
            SELECT CAST(:request AS text) UNION
            SELECT p.task_graph->>'request_id' FROM project_plans p JOIN lineage l ON l.id = p.project_goal_id)
        SELECT j.id::text AS id, j.worker_id, j.worker_type, j.capability_id, j.status, j.validation_status,
               j.usage_metadata->'measured_execution'->'device'->>'receipt_hash' AS receipt_hash
        FROM worker_jobs j WHERE j.project_id = CAST(:project AS uuid)
          AND j.request_id::text IN (SELECT id FROM requests WHERE id IS NOT NULL)
        ORDER BY j.queued_at DESC LIMIT :limit"""), values).mappings().all()  # noqa: S608 - fixed text
    files = session.execute(text(
        "SELECT job_id::text AS job_id, artifact_type, lower(sha256) AS sha256 FROM worker_job_artifacts "
        "WHERE job_id = ANY(CAST(:jobs AS uuid[])) ORDER BY created_at, id LIMIT 100"),
        {"jobs": [row["id"] for row in jobs]}).mappings().all()
    return {
        "home_goal_status": None if status is None else str(status),
        "assignments": [{"worker_id": str(row["worker_id"] or row["worker_type"]),
                         "capability": str(row["capability_id"]), "reason": str(row["status"])} for row in jobs],
        "artifacts": [{"artifact_id": f"{row['artifact_type']}:{row['job_id']}", "digest": row["sha256"]}
                      for row in files],
        "evidence": [{"evidence_id": f"job:{row['id']}", "summary": f"{row['status']} / {row['validation_status']}"}
                     for row in jobs if row["status"] in {"SUCCEEDED", "FAILED"}],
        "receipts": [{"receipt_id": str(row["receipt_hash"])} for row in jobs if row["receipt_hash"]],
    }


class LoopRuns:
    """The governed task loops as runs of the remote console."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def _rows(self, where: str, values: dict[str, Any]) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            found = session.execute(text(
                "SELECT l.id::text AS id, l.project_id::text AS project_id, l.status, l.started_at, l.completed_at, "
                "g.objective FROM task_loops l JOIN task_goals g ON g.id = l.task_goal_id "
                f"WHERE {where} ORDER BY l.created_at DESC LIMIT :limit"),  # noqa: S608 - fixed text below
                {**values, "limit": _MAX_LOOPS}).mappings().all()
        return [_loop_summary(dict(row)) for row in found]

    def of_projects(self, project_ids: list[str]) -> list[dict[str, Any]]:
        return self._rows("l.project_id::text = ANY(:ids)", {"ids": project_ids}) if project_ids else []

    def one(self, run_id: str) -> dict[str, Any] | None:
        return next(iter(self._rows("l.id::text = :id", {"id": run_id.removeprefix(LOOP_PREFIX)})), None)


def _loop_summary(row: dict[str, Any]) -> dict[str, Any]:
    status = str(row["status"])
    progress = ("VERIFIED" if status == "COMPLETED" else "FAILED" if status in _FAILED
                else "BLOCKED" if status in _STOPPED else "RUNNING")
    return {"run_id": LOOP_PREFIX + row["id"], "kind": "TASK_LOOP", "project_id": row["project_id"],
            "goal": row["objective"], "status": status, "progress_status": progress,
            "semantic_commit_status": "NOT_COMMITTED", "human_action_required": status == "WAITING_HUMAN",
            "started_at": None if row["started_at"] is None else str(row["started_at"]),
            "finished_at": str(row["completed_at"]) if status in _TERMINAL and row["completed_at"] else None,
            "artifacts": []}


class LoopControlBackend:
    """Pause and cancel of governed loops through ``loop.service``; any other run goes to ``others``.

    Resume stays at home: from a budget or human-wait stop it would let a loop run past what the owner approved. For
    the same reason only a RUNNING loop can be paused from here.
    """

    supports_pause = True
    supports_cancel = True

    def __init__(self, engine: Engine, others: ExecutionBackend) -> None:
        self._engine, self._runs, self._others = engine, LoopRuns(engine), others

    def exists(self, run_id: str) -> bool:
        if not run_id.startswith(LOOP_PREFIX):
            return self._others.exists(run_id)
        return self._runs.one(run_id) is not None

    def is_terminal(self, run_id: str) -> bool:
        if not run_id.startswith(LOOP_PREFIX):
            return self._others.is_terminal(run_id)
        row = self._runs.one(run_id)
        return row is not None and row["status"] in _TERMINAL

    def pause(self, run_id: str) -> bool:
        if not run_id.startswith(LOOP_PREFIX):
            return self._others.supports_pause and self._others.pause(run_id)
        loop_id = run_id.removeprefix(LOOP_PREFIX)
        with Session(self._engine) as session, session.begin():
            status = session.execute(text("SELECT status FROM task_loops WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                                     {"id": loop_id}).scalar_one_or_none()
            if status != "RUNNING":
                return False
            loop_service.pause_loop(session, loop_id)
        return True

    def resume(self, run_id: str) -> bool:
        return (not run_id.startswith(LOOP_PREFIX) and self._others.supports_pause and self._others.resume(run_id))

    def request_cancel(self, run_id: str) -> bool:
        if not run_id.startswith(LOOP_PREFIX):
            return self._others.supports_cancel and self._others.request_cancel(run_id)
        # The same cancel as at home: it also ends the running command, model call or job on another computer.
        cancel_run(None, run_id.removeprefix(LOOP_PREFIX), engine=self._engine,
                   session_factory=lambda _settings: sessionmaker(self._engine).begin())
        return True
