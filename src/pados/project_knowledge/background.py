# SPDX-License-Identifier: AGPL-3.0-only
"""The threads that read imported files, and how they end with the server.

``ThreadPoolExecutor`` is not used: Python waits for its threads when the process exits, so one long import would keep
a stopped server alive. These are daemon threads. Ending them at any moment is safe, because an import changes the
database only in whole transactions and its row, not its thread, says how far it came: the row stays open and is
reported as interrupted later, when it can be tried again.
"""
from __future__ import annotations

import sys
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from typing import Any

from fastapi import FastAPI

from pados.logging_config import get_logger

_LOG = get_logger("pados.project_knowledge")
Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


class WorkerPool:
    """At most ``workers`` calls at a time, in the order they came."""

    def __init__(self, workers: int, name: str) -> None:
        self._workers, self._name = workers, name
        self._change = threading.Condition()
        self._waiting: deque[tuple[Callable[..., object], tuple[Any, ...]]] = deque()
        self._threads: list[threading.Thread] = []
        self._idle, self._closed = 0, False

    def submit(self, call: Callable[..., object], *values: Any) -> None:
        with self._change:
            if self._closed:
                raise RuntimeError("the pool is closed")
            self._waiting.append((call, values))
            if self._idle < len(self._waiting) and len(self._threads) < self._workers:
                thread = threading.Thread(target=self._work, name=f"{self._name}-{len(self._threads)}", daemon=True)
                self._threads.append(thread)
                thread.start()
            self._change.notify()

    def _next(self) -> tuple[Callable[..., object], tuple[Any, ...]] | None:
        with self._change:
            self._idle += 1
            self._change.wait_for(lambda: bool(self._waiting) or self._closed)
            self._idle -= 1
            return self._waiting.popleft() if self._waiting else None

    def _work(self) -> None:
        while (item := self._next()) is not None:
            call, values = item
            try:
                call(*values)
            except Exception as exc:  # noqa: BLE001 - one failed call must not end the thread for the others
                _LOG.error("knowledge.worker_error", error_type=type(exc).__name__)

    def close(self) -> None:
        """Finish everything that was submitted, then end."""
        with self._change:
            self._closed = True
            self._change.notify_all()
        for thread in self._threads:
            thread.join()

    def stop(self) -> list[tuple[Any, ...]]:
        """Start nothing more and wait for nothing. Returns the values of the calls that will not run."""
        with self._change:
            self._closed = True
            dropped = [values for _, values in self._waiting]
            self._waiting.clear()
            self._change.notify_all()
        return dropped


class Heartbeat:
    """Calls ``beat`` again and again while it returns true. ``ensure`` starts it, once, when there is work."""

    def __init__(self, beat: Callable[[], bool], name: str) -> None:
        self._beat, self._name = beat, name
        self._lock = threading.Lock()
        self._running, self._asked = False, False

    def ensure(self, seconds: float) -> None:
        with self._lock:
            self._asked = True  # also seen by a thread that is just about to end
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._work, args=(seconds,), name=self._name, daemon=True).start()

    def _work(self, seconds: float) -> None:
        while True:
            time.sleep(seconds)
            try:
                going_on = self._beat()
            except Exception as exc:  # noqa: BLE001 - the database may be back at the next beat
                _LOG.warning("knowledge.heartbeat_missed", error_type=type(exc).__name__)
                continue
            with self._lock:
                self._running, self._asked = going_on or self._asked, False
                if not self._running:
                    return


def _forget_documents() -> None:
    """Remove what document readers of a killed PADOS left. A file of theirs may hold text of a document."""
    if sys.platform == "win32":
        from pados.execution.app_container import clear_leftovers

        threading.Thread(target=clear_leftovers, name="pados-reader-leftovers", daemon=True).start()


def knowledge_lifespan(inner: Lifespan | None) -> Lifespan:
    """Stop the imports when the server stops (``register_knowledge_routes`` names the service)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _forget_documents()
        async with inner(app) if inner is not None else nullcontext():
            try:
                yield
            finally:
                app.state.pados_knowledge.stop()

    return lifespan
