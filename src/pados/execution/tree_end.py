# SPDX-License-Identifier: AGPL-3.0-only
"""Linux: a PADOS worker that starts a program of someone else ends with PADOS, and that program's whole tree ends with it.

The kernel tells the worker when the PADOS that started it is gone, also when it was killed. The worker cannot hand this on:
the program it started could begin a new session or let its first process end. So the worker adopts every process whose
parent ends below it, and on the signal it ends all of them before itself. Standard library only; elsewhere nothing here
is needed (Windows: the job object is closed with PADOS).
"""
from __future__ import annotations

import ctypes
import os
import signal
import sys
import time
from typing import Any

_SET_PDEATHSIG, _SET_CHILD_SUBREAPER = 1, 36  # prctl
_SIGKILL = 9
_LONGEST = 10.0


def tree_ends_with(parent: int) -> bool:
    """Set it for this process and everything it starts later. ``parent`` is the PADOS that started this process; False when
    it is gone already or the kernel refuses, and then the caller must not go on. Call it from the main thread."""
    if not sys.platform.startswith("linux"):
        return True
    signal.signal(signal.SIGTERM, _end)
    try:
        prctl = ctypes.CDLL(None, use_errno=True).prctl
        held = prctl(_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0 and prctl(_SET_PDEATHSIG, int(signal.SIGTERM), 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False
    return held and os.getppid() == parent


def _end(_number: int, _frame: Any) -> None:
    deadline = time.monotonic() + _LONGEST
    while (left := _below(os.getpid())) and time.monotonic() < deadline:
        for pid in left:
            try:
                os.kill(pid, _SIGKILL)
            except ProcessLookupError:
                continue
        _reap()
        time.sleep(0.01)
    os._exit(128 + signal.SIGTERM)


def _reap() -> None:
    if sys.platform != "win32":
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass


def _below(root: int) -> list[int]:
    """Every process below ``root`` that still runs."""
    children: dict[int, list[int]] = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", encoding="ascii", errors="replace") as file:
                    state, above = file.read().rpartition(")")[2].split()[:2]  # the name before it may hold anything
            except OSError:
                continue
            if state != "Z":
                children.setdefault(int(above), []).append(int(name))
    found, look = [], [root]
    while look:
        below = children.get(look.pop(), [])
        found += below
        look += below
    return found
