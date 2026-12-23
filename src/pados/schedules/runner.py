# SPDX-License-Identifier: AGPL-3.0-only
"""The thread that looks at the schedules every few seconds while the server runs.

Everything it knows is in the database, so it needs nothing from before a restart. Every server process may run one;
``firing`` makes sure that a time is asked for once. What is in trouble is tried again after a growing pause.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime
from typing import Any

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from pados.logging_config import get_logger
from pados.operability.context import error_code_of
from pados.project_knowledge.background import Lifespan
from pados.schedules.firing import Firing, SessionFactory, look
from pados.schedules.store import utc_now

_LOG = get_logger("pados.schedules")
LOOK_SECONDS = 5.0
DOCUMENTS_EVERY = 3  # looks
RETRY_FIRST, RETRY_MAX = 5.0, 300.0
STOP_WAIT_SECONDS = 10.0
SILENT_SECONDS = 180.0
TELL_AFTER = 2  # looks that failed in a row


class ScheduleRunner:
    def __init__(self, settings: Any, sessions: SessionFactory, *, knowledge: Any = None,
                 look_seconds: float = LOOK_SECONDS, now: Callable[[], datetime] = utc_now) -> None:
        self._firing = Firing(settings, sessions, knowledge)
        self._look_seconds, self._now = look_seconds, now
        self.enabled = bool(getattr(settings, "schedules_enabled", True))
        self._stopping, self._lock = threading.Event(), threading.Lock()
        self._thread: threading.Thread | None = None
        self._resting: dict[str, tuple[int, float]] = {}  # id: failures, earliest next try
        self._looked: float | None = None
        self._error: str | None = None
        self._failed = 0

    def start(self) -> None:
        if self.enabled and self._thread is None:
            self._thread = threading.Thread(target=self._run, name="pados-schedules", daemon=True)
            self._thread.start()

    def stop(self, wait_seconds: float = STOP_WAIT_SECONDS) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(wait_seconds)
            if self._thread.is_alive():
                _LOG.warning("schedules.stop_not_finished")

    def _run(self) -> None:
        turn = 0
        while not self._stopping.is_set():
            self.look_once(documents=turn % DOCUMENTS_EVERY == 0)
            turn += 1
            self._stopping.wait(self._look_seconds)

    def look_once(self, *, documents: bool = True) -> None:
        """Never raises: the thread must outlive every failure."""
        try:
            trouble = look(self._firing, self._now, documents=documents, stopping=self._stopping.is_set, rest=self._rests)
        except Exception as exc:  # noqa: BLE001 - the database may be away
            code = "DATABASE_UNAVAILABLE" if isinstance(exc, SQLAlchemyError) else error_code_of(exc)
            self._failed += 1
            if self._failed == TELL_AFTER:  # one line for each trouble, not one every few seconds; the page shows it at once
                _LOG.warning("schedules.look_failed", error_code=code, error_type=type(exc).__name__)
            self._error = code
            return
        if self._failed >= TELL_AFTER:
            _LOG.info("schedules.look_recovered", failed_looks=self._failed)
        self._failed = 0
        moment = time.monotonic()
        with self._lock:
            kept = {key: value for key, value in self._resting.items() if value[1] > moment}
            again = {key: self._resting.get(key, (0, 0.0))[0] + 1 for key, _ in trouble}
            self._resting = {**kept, **{key: (count, moment + min(RETRY_MAX, RETRY_FIRST * 2 ** min(count - 1, 10)))
                                        for key, count in again.items()}}
            self._looked = moment
            self._error = trouble[0][1] if trouble else (self._error if kept else None)

    def _rests(self, key: str) -> bool:
        with self._lock:
            return self._resting.get(key, (0, 0.0))[1] > time.monotonic()

    def state(self) -> str:
        if not self.enabled:
            return "OFF"
        if self._thread is None:
            return "NOT_STARTED"
        if self._stopping.is_set() or not self._thread.is_alive():
            return "STOPPED"
        silent = self._looked is not None and time.monotonic() - self._looked > SILENT_SECONDS
        return "TROUBLE" if self._error or silent else "WORKING"

    def view(self) -> dict[str, Any]:
        return {"state": self.state(), "error": self._error}


def schedules_lifespan(settings: Any, sessions: SessionFactory, inner: Lifespan | None) -> Lifespan:
    """Outermost, so it stops asking and starting before the services it uses."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with inner(app) if inner is not None else nullcontext():
            runner = ScheduleRunner(settings, sessions, knowledge=getattr(app.state, "pados_knowledge", None))
            app.state.pados_schedules = runner
            runner.start()
            try:
                yield
            finally:
                await asyncio.to_thread(runner.stop)

    return lifespan
