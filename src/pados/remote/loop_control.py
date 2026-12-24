# SPDX-License-Identifier: AGPL-3.0-only
"""Pause and cancel of a TaskLoop from the Remote console, through the existing loop service.

Only narrowing. PAUSE works on a RUNNING loop alone: a loop that waits for a person or stopped on a failure or a budget
keeps the state that says so. There is no RESUME: it returns a loop to RUNNING past the stop, so it stays with the
control token on the home computer (``pados.identity.scopes``). Who may ask (``may_control_jobs`` and the project) is
decided before this module (``RemoteOperationsService``). The status is checked under the row lock, in one transaction
with the change. A pause while a step holds the loop is answered with ``JobBusy`` after a short wait, never a guess.
A cancel stops that step first (``step_driver.run_watch``). Few may wait at a time (``step_driver.slots``).
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pados.loop import service as loop_service
from pados.remote.jobs import JobBusy
from pados.step_driver import run_watch
from pados.step_driver.slots import ControlInProgress, Slots

LOOP_PREFIX = "loop:"
FINISHED = frozenset({"COMPLETED", "PARTIALLY_COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"})
_PAUSABLE = "RUNNING"
_PAUSE_WAIT = "4s"
_CANCEL_WAIT = "15s"  # a stopped command or model call lets go of the loop within seconds
# A waiting cancel takes two connections of the pool (15), a pause one: at least 6 stay for the reads.
_CANCELS = _PAUSES = 3
ACTOR_PREFIX = "REMOTE:"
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


class _NotAllowed(Exception):
    """The status of the loop does not allow the action. Nothing was changed."""


class LoopControlBackend:
    """``ExecutionBackend`` over task loops. A product-loop run is bounded and synchronous: it can not be stopped."""

    supports_pause = True
    supports_cancel = True

    def __init__(self, engine: Engine, run_summary: Callable[[str], dict[str, Any] | None]) -> None:
        self._engine = engine
        self._run_summary = run_summary
        self._cancels, self._pauses = Slots(_CANCELS), Slots(_PAUSES)

    def exists(self, run_id: str) -> bool:
        return self._run_summary(run_id) is not None

    def is_terminal(self, run_id: str) -> bool:
        row = self._run_summary(run_id)
        return bool(row and row.get("finished_at"))

    def pause(self, run_id: str, actor_id: str) -> bool:
        def change(loop_id: str) -> None:
            with (self._pauses.one(loop_id),
                  self._held(loop_id, lambda status: status == _PAUSABLE, _PAUSE_WAIT) as session):
                loop_service.pause_loop(session, loop_id, actor=f"{ACTOR_PREFIX}{actor_id}")

        return self._change(run_id, change)

    def resume(self, run_id: str) -> bool:
        return False

    def request_cancel(self, run_id: str, actor_id: str) -> bool:
        """The cancel of the home computer (``cancel_run``): a command or a model call that runs now is stopped."""
        def change(loop_id: str) -> None:
            run_watch.cancel_run(None, loop_id, engine=self._engine, actor=f"{ACTOR_PREFIX}{actor_id}", slots=self._cancels,
                                 session_factory=lambda _s: self._held(loop_id, lambda status: status not in FINISHED,
                                                                       _CANCEL_WAIT))

        return self._change(run_id, change)

    @contextmanager
    def _held(self, loop_id: str, allowed: Callable[[str], bool], wait: str) -> Iterator[Session]:
        """One transaction with the loop's row locked and its status checked."""
        with Session(self._engine) as session, session.begin():
            session.execute(text(f"SET LOCAL lock_timeout = '{wait}'"))
            if not allowed(str(loop_service.get_loop_for_update(session, loop_id)["status"])):
                raise _NotAllowed
            yield session

    @staticmethod
    def _change(run_id: str, change: Callable[[str], None]) -> bool:
        loop_id = loop_id_of(run_id)
        if loop_id is None:
            return False
        try:
            change(loop_id)
        except _NotAllowed:
            return False
        except ControlInProgress as exc:
            raise JobBusy(run_id) from exc
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
                raise JobBusy(run_id) from exc
            raise
        return True
