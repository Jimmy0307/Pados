# SPDX-License-Identifier: AGPL-3.0-only
"""The lock of ``packages/cli/lib/lifecycle-lock.js``, for the one step that Python does alone: deleting the data.

A named pipe (Windows) or an abstract socket (Linux) whose name only this ``PADOS_HOME`` knows. It cannot be made twice, and
the operating system takes it away when its owner ends.
"""
from __future__ import annotations

import re
import socket
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

ID_FILE = Path("state") / "lifecycle.id"
_WAIT_SECONDS = 30.0
_DUPLEX, _FIRST_INSTANCE, _REJECT_REMOTE = 0x3, 0x80000, 0x8


class LifecycleBusy(RuntimeError):
    code = "PADOS_BUSY"


def _take(name: str) -> Callable[[], None] | None:
    """A function that gives it back, or ``None`` when another process has it."""
    if sys.platform == "win32":
        import _winapi

        try:
            handle = _winapi.CreateNamedPipe(rf"\\.\pipe\pados-{name}", _DUPLEX | _FIRST_INSTANCE, _REJECT_REMOTE, 1, 0, 0, 0, 0)
        except OSError:
            return None
        return lambda: _winapi.CloseHandle(handle)
    server = socket.socket(socket.AF_UNIX)
    try:
        server.bind(f"\0pados-{name}")
    except OSError:
        server.close()
        return None
    return server.close


@contextmanager
def lifecycle(home: Path, *, wait: float = _WAIT_SECONDS) -> Iterator[None]:
    """Without the id file no command ever took the lock here, so there is nothing to wait for."""
    try:
        name = (home / ID_FILE).read_text(encoding="ascii").strip()
    except FileNotFoundError:
        yield
        return
    if not re.fullmatch(r"[0-9a-f]{32}", name):
        raise LifecycleBusy(LifecycleBusy.code)
    deadline = time.monotonic() + wait
    while (release := _take(name)) is None:
        if time.monotonic() > deadline:
            raise LifecycleBusy(LifecycleBusy.code)
        time.sleep(0.25)
    try:
        yield
    finally:
        release()
