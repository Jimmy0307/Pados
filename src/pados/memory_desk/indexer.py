# SPDX-License-Identifier: AGPL-3.0-only
"""New and changed memories are read by the local model without anybody pressing a button.

One daemon thread looks every few seconds for texts the model has not read and gives them to ``index_some``, the same
batches as the button of the Memory page. It writes search vectors and nothing else. Without the model it does not touch
the database. It ends with the server; a text that was not reached is read the next time. A project whose texts cannot be
read is tried again later and later; the other projects do not wait for it.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext
from typing import Any

from fastapi import FastAPI
from sqlalchemy.orm import Session

from pados.logging_config import get_logger
from pados.memory_desk.meaning import index_some, unread_projects
from pados.project_knowledge.background import Lifespan
from pados.project_knowledge.indexing import Embedder

_LOG = get_logger("pados.memory_desk")
LOOK_SECONDS, REST_MAX = 5.0, 300.0
STOP_WAIT_SECONDS = 5.0


class MemoryIndexer:
    def __init__(self, sessions: Callable[[], AbstractContextManager[Session]], embedder: Embedder,
                 look_seconds: float = LOOK_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._sessions, self._embedder, self._look_seconds = sessions, embedder, look_seconds
        self._clock = clock
        self._resting: dict[str, tuple[int, float]] = {}  # project: failures in a row, and when it is tried again
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="pados-memory-index", daemon=True)
            self._thread.start()

    def stop(self, wait_seconds: float = STOP_WAIT_SECONDS) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(wait_seconds)

    def _run(self) -> None:
        failures = 0
        while not self._stopping.is_set():
            projects, problem = self._unread()
            failures = failures + 1 if problem else 0
            if failures == 1:  # one line for each trouble, not one every few seconds
                _LOG.warning("memory.index_failed", error_code=problem)
            self._read_all(projects)
            self._stopping.wait(self._rest(failures))

    def _rest(self, failures: int) -> float:
        return float(min(REST_MAX, self._look_seconds * 2 ** min(failures, 10)))

    def look_once(self) -> str | None:
        """Read what is unread. Returns the first thing that went wrong, or None."""
        projects, problem = self._unread()
        return problem or self._read_all(projects)

    def _unread(self) -> tuple[list[str], str | None]:
        """Never raises, like everything the thread calls: it must outlive every failure."""
        try:
            if self._embedder.unavailable() is not None:
                return [], None  # not installed or switched off: search goes by words, which is no failure
            with self._sessions() as session:
                return unread_projects(session, self._embedder.model), None
        except Exception as exc:  # noqa: BLE001 - the database may be away
            return [], type(exc).__name__

    def _read_all(self, projects: list[str]) -> str | None:
        first: str | None = None
        for project_id in projects:
            failures, again = self._resting.get(project_id, (0, 0.0))
            if self._stopping.is_set() or (failures and self._clock() < again):
                continue
            try:
                problem = self._read(project_id)
            except Exception as exc:  # noqa: BLE001 - one project must not stop the ones after it
                problem = type(exc).__name__
            if problem is None:
                self._resting.pop(project_id, None)
                continue
            if not failures:
                _LOG.warning("memory.index_failed", error_code=problem, project_id=project_id)
            self._resting[project_id] = (failures + 1, self._clock() + self._rest(failures + 1))
            first = first or problem
        return first

    def _read(self, project_id: str) -> str | None:
        read = -1
        while not self._stopping.is_set():
            state = index_some(self._sessions, project_id, self._embedder)
            if state["reason"] is not None:
                return str(state["reason"])
            if state["indexed"] >= state["total"] or state["indexed"] <= read:
                return None
            read = int(state["indexed"])
        return None


def memory_index_lifespan(settings: Any, sessions: Callable[[Any], AbstractContextManager[Session]],
                          inner: Lifespan | None) -> Lifespan:
    """Around the knowledge service, whose model it borrows, so it stops first."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with inner(app) if inner is not None else nullcontext():
            knowledge = getattr(app.state, "pados_knowledge", None)
            indexer = MemoryIndexer(lambda: sessions(settings), knowledge.embedder) if knowledge is not None else None
            if indexer is not None:
                indexer.start()
            try:
                yield
            finally:
                if indexer is not None:
                    await asyncio.to_thread(indexer.stop)

    return lifespan
