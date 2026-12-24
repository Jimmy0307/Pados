# SPDX-License-Identifier: AGPL-3.0-only
"""One step of a run that can be stopped while it works, and the cancel that stops it.

A registered command runs inside the transaction that holds the loop's row, so a cancel would wait for the command to
end and the step could not read that a cancel is waiting. The two sides therefore meet at a PostgreSQL advisory lock:
the cancel holds it while it works, the step looks whether it is held. The lock belongs to a connection, so a process
that dies leaves nothing behind, and it works between processes. It is a signal and never authority: ``cancel_loop``
still does the cancelling under its own rules.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from pados.compute_node.targets import refresh_devices
from pados.db import get_engine
from pados.logging_config import get_logger
from pados.loop import service as loop_service
from pados.operability.stop_signal import RUN_CANCELLED, SERVER_STOPPING, watching
from pados.step_driver.slots import Slots

_LOG = get_logger("pados.step_driver")
CHECK_SECONDS = 0.25
CANCEL_WAIT_MS = 5000
# Of the home computer, in this process. A pause or a resume that waits has no place among the cancels.
_HOME_CANCELS, _HOME_PAUSES, _HOME_RESUMES = Slots(8), Slots(8), Slots(8)
SessionFactory = Callable[[Any], Any]

_ASKED = text("""
    SELECT pg_try_advisory_lock_shared(hashtextextended(:key, 0)) AS free,
           EXISTS (SELECT 1 FROM task_loops WHERE id = CAST(:loop AS uuid) AND status = 'CANCELLED')
           OR EXISTS (SELECT 1 FROM task_loop_iterations i JOIN worker_jobs j ON j.id = i.job_id
                      WHERE i.loop_id = CAST(:loop AS uuid) AND i.status = 'RUNNING' AND j.status = 'CANCELLED')
           AS cancelled""")


def _cancel_key(loop_id: str) -> str:
    return f"pados:loop-cancel:{str(loop_id).lower()}"


class RunWatch:
    """Answers ``stop_reason`` for one loop: the server is stopping, or somebody cancels the run.

    Its connection is opened at the first question, so a step that ends at once costs nothing. A database that does
    not answer is not a reason to stop.
    """

    def __init__(self, engine: Engine, loop_id: str, stopping: threading.Event | None = None) -> None:
        self._engine, self._loop_id, self._stopping = engine, loop_id, stopping
        self._lock = threading.Lock()
        self._connection: Connection | None = None
        self._reason: str | None = None
        self._next = 0.0

    def __call__(self) -> str | None:
        if self._stopping is not None and self._stopping.is_set():
            return SERVER_STOPPING
        with self._lock:
            if self._reason is None and time.monotonic() >= self._next:
                self._next = time.monotonic() + CHECK_SECONDS
                self._reason = RUN_CANCELLED if self._cancelled() else None
            return self._reason

    def _cancelled(self) -> bool:
        try:
            if self._connection is None:
                self._connection = self._engine.connect().execution_options(isolation_level="AUTOCOMMIT")
            values = {"key": _cancel_key(self._loop_id), "loop": self._loop_id}
            free, cancelled = self._connection.execute(_ASKED, values).one()
            if free:
                self._connection.execute(text("SELECT pg_advisory_unlock_shared(hashtextextended(:key, 0))"), values)
            return bool(cancelled) or not free
        except SQLAlchemyError as exc:
            _LOG.warning("step_driver.watch_failed", error_type=type(exc).__name__)
            self._drop()
            return False

    def _drop(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            connection.invalidate()  # never give a connection back that may still hold the shared lock
            connection.close()

    def close(self) -> None:
        with self._lock:
            self._drop()


@contextmanager
def _engine(settings: Any, engine: Engine | None) -> Iterator[Engine]:
    if engine is not None:
        yield engine
        return
    made = get_engine(settings)
    try:
        yield made
    finally:
        made.dispose()


def step_loop(settings: Any, *, loop_id: str, artifact_root: Path, idempotency_key: str,
              session_factory: SessionFactory, engine: Engine | None = None,
              stopping: threading.Event | None = None) -> dict[str, Any]:
    """The existing governed step (``loop_service.run_step``), stoppable while its command or model call runs."""
    refresh_devices(settings)
    with _engine(settings, engine) as chosen:
        watch = RunWatch(chosen, loop_id, stopping)
        try:
            with watching(watch):
                return loop_service.run_step(settings, loop_id=loop_id, artifact_root=artifact_root,
                                             idempotency_key=idempotency_key, session_factory=session_factory)
        finally:
            watch.close()


@contextmanager
def _announced(engine: Engine, loop_id: str) -> Iterator[None]:
    """Hold the cancel lock. Without it (the database refuses) the cancel still works, after the running command."""
    connection: Connection | None = None
    try:
        connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        connection.execute(text("SELECT set_config('statement_timeout', :ms, false)"), {"ms": str(CANCEL_WAIT_MS)})
        connection.execute(text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), {"key": _cancel_key(loop_id)})
    except SQLAlchemyError as exc:
        _LOG.warning("step_driver.cancel_not_announced", error_type=type(exc).__name__)
    try:
        yield
    finally:
        if connection is not None:
            connection.invalidate()  # ends the session, and with it the lock
            connection.close()


def cancel_run(settings: Any, loop_id: str, *, session_factory: SessionFactory,
               engine: Engine | None = None, actor: str | None = None, slots: Slots = _HOME_CANCELS) -> dict[str, Any]:
    """Stop what the run is doing now, then the existing governed cancel. ``slots``: those of the surface that asks."""
    with (slots.one(loop_id), _engine(settings, engine) as chosen, _announced(chosen, loop_id),
          session_factory(settings) as session):
        return loop_service.cancel_loop(session, loop_id, actor=actor)


def pause_run(settings: Any, loop_id: str, *, session_factory: SessionFactory, engine: Engine | None = None) -> dict[str, Any]:
    """The existing governed pause. It waits until the step that runs now has ended."""
    del engine  # the same call as ``cancel_run``; a pause needs no connection beside its session
    with _HOME_PAUSES.one(loop_id), session_factory(settings) as session:
        return loop_service.pause_loop(session, loop_id)


def resume_run(settings: Any, loop_id: str, *, session_factory: SessionFactory, engine: Engine | None = None) -> dict[str, Any]:
    """The existing governed resume. It waits for the row of the run, so only a few may wait at a time."""
    del engine  # the same call as ``cancel_run``
    with _HOME_RESUMES.one(loop_id), session_factory(settings) as session:
        return loop_service.resume_loop(session, loop_id)
