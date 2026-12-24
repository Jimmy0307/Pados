# SPDX-License-Identifier: AGPL-3.0-only
"""The two pipes to a model worker that may be taken over: one request, one answer, and never a wait without a limit.

A thread writes and a thread reads, so the caller's deadline also covers a worker that does not take its request. A line
that nobody asked for is not kept: it ends the worker. A process that the worker left behind may hold a pipe open; then the
thread at that pipe stays with it, and nobody waits for either.
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import IO, Final

UNASKED: Final = "MODEL_WORKER_PROTOCOL_INVALID"
TOO_LARGE: Final = "MODEL_WORKER_OUTPUT_TOO_LARGE"
CLOSE_SECONDS: Final = 1.0
_CHUNK: Final = 64 * 1024


class WorkerPipe:
    """``broken`` is told, once, why the worker has to end; it must end it. The first line is expected without a request."""

    def __init__(self, stdin: IO[bytes], stdout: IO[bytes], name: str, limit: int, broken: Callable[[str], None]) -> None:
        self._stdin, self._stdout, self._limit, self._broken = stdin, stdout, limit, broken  # both unbuffered
        self._changed = threading.Condition()
        self._request: bytes | None = None
        self._answer: bytes | None = None
        self._asked, self._ended = True, False
        self._threads = [(stream, threading.Thread(target=target, daemon=True, name=f"pados-model-worker-{end}-{name}"))
                         for stream, target, end in ((stdin, self._write, "writer"), (stdout, self._read, "reader"))]
        for _, thread in self._threads:
            thread.start()

    def ask(self, request: bytes | None, until: float) -> bytes:
        """The answer; empty when the worker ended. ``TimeoutError`` at ``until`` (monotonic)."""
        with self._changed:
            if request is not None and not self._ended:
                self._asked, self._request = True, request
                self._changed.notify_all()
            self._changed.wait_for(lambda: self._answer is not None or self._ended, max(0.0, until - time.monotonic()))
            answer, self._answer = self._answer, None
            if answer is None and not self._ended:
                raise TimeoutError
            return answer or b""

    def _write(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._request is not None or self._ended)
                request, self._request = self._request, None
            if request is None:
                return
            view = memoryview(request)
            try:
                while view:
                    view = view[os.write(self._stdin.fileno(), view[:_CHUNK]):]
            except (OSError, ValueError):
                return  # the worker closed its input: its end, or the deadline, tells the caller

    def _read(self) -> None:
        line = bytearray()
        reason: str | None = None
        while reason is None:
            try:
                chunk = os.read(self._stdout.fileno(), _CHUNK)
            except (OSError, ValueError):
                chunk = b""
            if not chunk:
                break
            reason = self._take(line, chunk)
        if reason is not None:
            self._broken(reason)  # before the caller wakes up, who then finds the reason
        with self._changed:
            self._ended = True
            self._changed.notify_all()

    def _take(self, line: bytearray, chunk: bytes) -> str | None:
        """Add what arrived; the reason when the worker has to end."""
        with self._changed:
            if not self._asked:
                return UNASKED
            head, end, rest = chunk.partition(b"\n")
            line.extend(head)
            if len(line) > self._limit:
                return TOO_LARGE
            if end:
                self._answer, self._asked = bytes(line), False
                line.clear()
                self._changed.notify_all()
            return UNASKED if rest else None

    def close(self) -> None:
        """After the worker was ended. A stream whose thread still waits stays open: closing it would wait as well."""
        with self._changed:
            self._ended = True
            self._changed.notify_all()
        for stream, thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(CLOSE_SECONDS)
            if not thread.is_alive():
                try:
                    stream.close()
                except OSError:
                    pass
