# SPDX-License-Identifier: AGPL-3.0-only
"""What lets a governed TaskLoop keep going: lease renewal during a long model call, a retried step that becomes
selectable again, and the loop's execution-time budget.

Nothing here grants authority. Renewal only extends a lease the owner still holds, the result fences of OP-004 stay
as they are, and the approval is revalidated before every step, resumed or not.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.logging_config import get_logger
from pados.loop.schemas import ProgressSnapshot

_LOG = get_logger("pados.task_loop")

LEASE_RENEWAL_SECONDS = 60.0  # five chances to renew within one five-minute lease
_LOCK_TIMEOUT = "2s"
_JOIN_SECONDS = 5.0
_RETRYABLE_STEP_SQL = "('FAILED', 'TIMED_OUT', 'BLOCKED')"


def renew_lease(session: Session, loop_id: str, owner: str) -> bool:
    """Extend the lease only while ``owner`` still holds it; False when it was taken over or is gone."""
    session.execute(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    row = session.execute(text(
        "UPDATE task_loop_leases SET lease_expires_at = now() + interval '5 minutes', heartbeat_at = now() "
        "WHERE loop_id = CAST(:id AS uuid) AND owner_instance = :owner RETURNING owner_instance"),
        {"id": loop_id, "owner": owner}).first()
    return row is not None


@contextmanager
def lease_heartbeat(scope: Callable[[Any], Any], settings: Any, *, loop_id: str, owner: str,
                    interval_seconds: float | None = None) -> Iterator[None]:
    """Renew ``owner``'s lease in the background while a call longer than the lease runs.

    Every renewal is its own short transaction. A lost lease ends the renewals (it is never taken back); a database
    error is logged and the next beat tries again. The caller's fence still decides whether the result counts.
    """
    stopped = threading.Event()
    interval = LEASE_RENEWAL_SECONDS if interval_seconds is None else interval_seconds

    def beat() -> None:
        while not stopped.wait(interval):
            try:
                with scope(settings) as session:
                    held = renew_lease(session, loop_id, owner)
            except Exception as exc:  # noqa: BLE001 - one failed beat must not end the renewals
                _LOG.warning("task_loop.lease.renewal_failed", outcome="failed", error_type=type(exc).__name__,
                             owner=owner)
                continue
            if not held:
                _LOG.warning("task_loop.lease.lost", outcome="rejected", error_code="LOOP_LEASE_LOST", owner=owner)
                return

    thread = threading.Thread(target=beat, name="pados-loop-lease", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(_JOIN_SECONDS)


def without_open_failure(after: ProgressSnapshot) -> ProgressSnapshot:
    """``after`` without the one failed step that is about to be attempted again."""
    return after.model_copy(update={"tests_failed": max(0, after.tests_failed - 1),
                                    "blocker_count": max(0, after.blocker_count - 1)})


def reopen_step(session: Session, step_id: str) -> bool:
    """Make a step that did not pass selectable again; its attempt count is kept, so the retry limit still binds."""
    return session.execute(text(
        f"UPDATE task_plan_steps SET status = 'READY' WHERE id = CAST(:id AS uuid) AND status IN {_RETRYABLE_STEP_SQL} "
        "RETURNING id"), {"id": step_id}).first() is not None


def reopen_last_step(session: Session, loop_id: str) -> str | None:
    """Reopen the step of the loop's latest decided iteration if it did not pass; returns its id."""
    step_id = session.execute(text(
        "SELECT step_id::text FROM task_loop_iterations WHERE loop_id = CAST(:id AS uuid) AND status = 'DECIDED' "
        "ORDER BY iteration_number DESC LIMIT 1"), {"id": loop_id}).scalar_one_or_none()
    return str(step_id) if step_id is not None and reopen_step(session, str(step_id)) else None


def execution_seconds(session: Session, loop_id: str) -> float:
    """Time spent in this loop's finished iterations. Waiting for a person or a paused loop does not count."""
    value = session.execute(text(
        "SELECT COALESCE(SUM(EXTRACT(EPOCH FROM (completed_at - started_at))), 0) FROM task_loop_iterations "
        "WHERE loop_id = CAST(:id AS uuid) AND completed_at IS NOT NULL"), {"id": loop_id}).scalar_one()
    return float(value)
