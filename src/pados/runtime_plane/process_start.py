# SPDX-License-Identifier: AGPL-3.0-only
"""When a process started, as a number that never changes while it lives: with the process id it says "still the same program".

``psutil.Process.create_time`` is not that number on Linux. It is the start in ticks since the boot plus the time of the boot, and the
kernel works the time of the boot out from the clock of the computer each time it is asked: the clock is corrected, and the same process
gets another creation time (measured in WSL 2: four seconds within a minute and a half). A program that PADOS had paused was then taken
for one that is gone, and stayed paused.
"""
from __future__ import annotations

import hashlib
import os
import sys
from functools import lru_cache
from pathlib import Path

import psutil  # type: ignore[import-untyped]

TOLERANCE_SECONDS = 0.01
_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_START_AFTER_NAME = 19  # field 22 of /proc/PID/stat, counted from the state, which follows the name in brackets


@lru_cache(maxsize=1)
def _boot_number() -> int:
    """A number of this boot, so that the same process id at the same tick after a restart is another program."""
    try:
        return int(hashlib.sha256(_BOOT_ID.read_bytes().strip()).hexdigest()[:8], 16)
    except OSError:
        return 0


def ticks_in(stat: bytes) -> int:
    """The start in ``/proc/PID/stat``. The name in brackets is chosen by the program and can hold blanks and brackets."""
    return int(stat[stat.rindex(b")") + 1:].split()[_START_AFTER_NAME])


def _ticks(pid: int) -> int:
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes()
    except (FileNotFoundError, ProcessLookupError):
        if psutil.pid_exists(pid):  # /proc hides it: "cannot tell" is not "gone"
            raise psutil.AccessDenied(pid) from None
        raise psutil.NoSuchProcess(pid) from None
    except PermissionError:
        raise psutil.AccessDenied(pid) from None
    return ticks_in(stat)


def process_start(process: psutil.Process) -> float:
    """The start of ``process``, only to be compared with another value of this function. On Linux it is not a time of day.

    Raises ``psutil.NoSuchProcess`` or ``psutil.AccessDenied`` like the methods of ``psutil.Process``."""
    if sys.platform != "linux":
        return float(process.create_time())
    return _boot_number() + _ticks(process.pid) / os.sysconf("SC_CLK_TCK")


def start_or_none(process: psutil.Process) -> float | None:
    try:
        return process_start(process)
    except psutil.Error:
        return None


def same_process(pid: int, started: float) -> psutil.Process | None:
    """The process with this id AND this start, or None when it is certainly gone. "Cannot tell" raises another ``psutil.Error``."""
    try:
        process = psutil.Process(pid)
        return process if abs(process_start(process) - started) <= TOLERANCE_SECONDS else None
    except psutil.NoSuchProcess:
        return None
