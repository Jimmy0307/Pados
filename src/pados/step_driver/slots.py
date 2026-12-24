# SPDX-License-Identifier: AGPL-3.0-only
"""How many pause, resume and cancel requests of one surface may wait for a run at the same time.

Each one holds database connections and a thread until the run lets go. Without a limit a person who presses often, or one
who means harm, uses up what the reads need. A request without a place is refused at once and changes nothing. Every
surface has places of its own, so a phone can not take those of the home computer.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class ControlInProgress(ValueError):
    """The same is already waiting for this run, or too many wait. Nothing was changed."""

    def __init__(self) -> None:
        super().__init__("LOOP_CONTROL_IN_PROGRESS")


class Slots:
    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._held: frozenset[str] = frozenset()
        self._lock = threading.Lock()

    @contextmanager
    def one(self, loop_id: str) -> Iterator[None]:
        key = str(loop_id).lower()
        with self._lock:
            if key in self._held or len(self._held) >= self._limit:
                raise ControlInProgress
            self._held = self._held | {key}
        try:
            yield
        finally:
            with self._lock:
                self._held = self._held - {key}
