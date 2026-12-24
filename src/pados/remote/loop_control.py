# SPDX-License-Identifier: AGPL-3.0-only
"""Pause and cancel of a TaskLoop from the Remote console, through the existing loop service.

Only narrowing. PAUSE works on a RUNNING loop alone: a loop that waits for a person or stopped on a failure or a budget
keeps the state that says so. There is no RESUME: it returns a loop to RUNNING past the stop, so it stays with the
control token on the home computer (``pados.identity.scopes``). Who may ask (``may_control_jobs`` and the project) is
decided before this module (``RemoteOperationsService``). The status is checked under the row lock, in one transaction
with the change. While a step holds the loop the answer is ``JobBusy`` after a short wait, never a guess.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pados.loop import service as loop_service
from pados.remote.jobs import JobBusy

LOOP_PREFIX = "loop:"
FINISHED = frozenset({"COMPLETED", "PARTIALLY_COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"})
_PAUSABLE = "RUNNING"
_LOCK_WAIT = "4s"
_LOCK_NOT_AVAILABLE = "55P03"


def controls_for(status: str) -> list[str]:
    """What this module would accept now, for the buttons of the console."""
    if status in FINISHED:
        return []
    return ["pause", "cancel"] if status == _PAUSABLE else ["cancel"]


def loop_id_of(run_id: str) -> str | None:
    try:
        return str(UUID(run_id.removeprefix(LOOP_PREFIX))) if run_id.startswith(LOOP_PREFIX) else None
    except ValueError:
        return None


class LoopControlBackend:
    """``ExecutionBackend`` over task loops. A product-loop run is bounded and synchronous: it can not be stopped."""

    supports_pause = True
    supports_cancel = True

    def __init__(self, engine: Engine, run_summary: Callable[[str], dict[str, Any] | None]) -> None:
        self._engine = engine
        self._run_summary = run_summary

    def exists(self, run_id: str) -> bool:
        return self._run_summary(run_id) is not None

    def is_terminal(self, run_id: str) -> bool:
        row = self._run_summary(run_id)
        return bool(row and row.get("finished_at"))

    def pause(self, run_id: str) -> bool:
        return self._change(run_id, lambda status: status == _PAUSABLE, loop_service.pause_loop)

    def resume(self, run_id: str) -> bool:
        return False

    def request_cancel(self, run_id: str) -> bool:
        return self._change(run_id, lambda status: status not in FINISHED, loop_service.cancel_loop)

    def _change(self, run_id: str, allowed: Callable[[str], bool], change: Callable[[Session, str], object]) -> bool:
        loop_id = loop_id_of(run_id)
        if loop_id is None:
            return False
        try:
            with Session(self._engine) as session, session.begin():
                session.execute(text(f"SET LOCAL lock_timeout = '{_LOCK_WAIT}'"))
                status = str(loop_service.get_loop_for_update(session, loop_id)["status"])
                if not allowed(status):
                    return False
                change(session, loop_id)
                return True
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
                raise JobBusy(run_id) from exc
            raise
