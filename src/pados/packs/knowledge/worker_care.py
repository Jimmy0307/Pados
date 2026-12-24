# SPDX-License-Identifier: AGPL-3.0-only
"""When the worker of the search model may start, and when it ends.

It is started by the first text, serves all the following ones, and ends after a while without work, which gives its
memory back. One that ended by itself or had to be ended starts again with the next text, but not for ever: after some
failures within a while the search goes on by words until the first of them is old. Questions and passages are counted
apart, so an import that fails does not take the search by meaning from everybody.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final

RESTING: Final = "MODEL_WORKER_RESTING"
# The worker ended, or did not start: not the engine's refusal of one text.
WORKER_ENDED: Final = frozenset({
    "LOCAL_MODEL_TIMEOUT", "MODEL_WORKER_EXITED", "MODEL_WORKER_MEMORY_LIMIT", "MODEL_WORKER_MEMORY_REFUSED",
    "MODEL_WORKER_START_FAILED", "MODEL_WORKER_PROTOCOL_INVALID", "MODEL_WORKER_OUTPUT_TOO_LARGE"})


@dataclass(frozen=True)
class CareLimits:
    idle_seconds: float = 300.0
    failures: int = 3
    passage_failures: int = 6
    window_seconds: float = 600.0
    waiting: int = 8  # questions at one time, the one that is computed included; the same number for passages


class Budget:
    """How often the worker may fail within a while."""

    def __init__(self, failures: int, window_seconds: float) -> None:
        self._window, self._clock = window_seconds, time.monotonic
        self._lock = threading.Lock()
        self._failed: deque[float] = deque(maxlen=failures)

    def refusal(self) -> str | None:
        with self._lock:
            resting = len(self._failed) == self._failed.maxlen and self._clock() - self._failed[0] < self._window
        return RESTING if resting else None

    def failed(self, code: str) -> bool:
        """Whether the worker ended with this failure, which then counts."""
        if code not in WORKER_ENDED:
            return False
        with self._lock:
            self._failed.append(self._clock())
        return True

    def forgive(self, failures: int) -> None:
        """The last failures had one text as their reason, and it is not tried again."""
        with self._lock:
            for _ in range(min(failures, len(self._failed))):
                self._failed.pop()


class WorkerCare:
    def __init__(self, stop: Callable[[], None], limits: CareLimits) -> None:
        self._stop, self._limits, self._clock = stop, limits, time.monotonic
        self.questions = Budget(limits.failures, limits.window_seconds)
        self.passages = Budget(limits.passage_failures, limits.window_seconds)
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._using, self._used = 0, 0.0

    @contextmanager
    def use(self) -> Iterator[None]:
        with self._lock:
            self._using += 1
        try:
            yield
        finally:
            with self._lock:
                self._using -= 1
                self._used = self._clock()
                if self._timer is None:
                    self._wait(self._limits.idle_seconds)

    def _wait(self, seconds: float) -> None:
        self._timer = threading.Timer(seconds, self._look)
        self._timer.daemon = True
        self._timer.name = "pados-model-idle"
        self._timer.start()

    def _look(self) -> None:
        with self._lock:
            left = self._limits.idle_seconds if self._using else self._used + self._limits.idle_seconds - self._clock()
            if left > 0:
                self._wait(left)
                return
            self._timer = None
        self._stop()  # waits for its turn; a text that came meanwhile starts a new worker
