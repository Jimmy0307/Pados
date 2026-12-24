# SPDX-License-Identifier: AGPL-3.0-only
"""A trusted program (an agent's command line) whose whole process tree is bounded and ends with the call.

Output goes to files, not pipes: a surviving child that still holds a pipe could otherwise keep the caller waiting
after the time limit. This is not a sandbox; code written by an agent runs only in ``sandbox``.
"""
from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import psutil  # type: ignore[import-untyped]  # no stubs are pinned

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox.base import SandboxResult
from pados.dev_factory.sandbox.interpreter import lies_in, without
from pados.execution.windows_job import ContainmentError, EndsWithParent
from pados.operability.stop_signal import POLL_SECONDS, is_watched, stop_reason

MAX_READ = 16 * 1024 * 1024
_SUSPENDED = 0x4
_SET_CHILD_SUBREAPER = 36  # prctl
_PROGRAMS = ("git", "codex", "claude")


def trusted_program(name: str, project: Sequence[Path] = ()) -> str:
    """The program from an absolute PATH entry. Windows would look in the current directory first, and that may be a
    checkout somebody else wrote. A PATH entry in ``project`` is passed over: its programs are the project's."""
    ends = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if sys.platform == "win32" else [""]
    here = Path.cwd()
    for folder in without(os.environ.get("PATH", ""), project).split(os.pathsep):
        if not folder or not Path(folder).is_absolute() or Path(folder) == here:
            continue
        for end in ends:
            found = Path(folder) / (name + end.lower())
            if found.is_file() and os.access(found, os.X_OK):
                return str(found)
    raise FactoryError(f"{name.upper()}_NOT_INSTALLED")


def programs(project: Sequence[Path]) -> dict[str, str | None]:
    """The programs of this computer that a run would use outside the sandbox. They are part of what a person approves.
    One that is not installed is None and stays that way for the run. One that lies in the project is refused."""
    found: dict[str, str | None] = {}
    for name in _PROGRAMS:
        try:
            found[name] = trusted_program(name)
        except FactoryError:
            found[name] = None
        if found[name] is not None and lies_in(Path(str(found[name])), project):
            raise FactoryError("PROGRAM_LIES_IN_THE_PROJECT")
    return found


def bounded(argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], data: bytes, timeout: float, logs: Path,
            end_when: Callable[[bytes], bool] | None = None) -> SandboxResult:
    """``end_when`` reads the output so far and can end the program before it does more. A person's stop ends it too."""
    source, log = logs / "input", logs / "output"
    source.write_bytes(data)
    job = EndsWithParent() if sys.platform == "win32" else None
    others = _adopt_orphans()
    flags = _SUSPENDED | getattr(subprocess, "CREATE_NO_WINDOW", 0) if job else 0
    try:
        with source.open("rb") as stdin, log.open("wb") as stdout:
            process = subprocess.Popen(list(argv), cwd=cwd, env=dict(env), stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL,
                                       creationflags=flags, start_new_session=job is None)
        try:
            if job:
                job.adopt(process.pid)
            code, stopped = _wait(process, timeout, log, end_when)
        finally:
            _end(process, job, others)
    except (OSError, ContainmentError):
        raise FactoryError("AGENT_START_FAILED") from None
    finally:
        if job:
            job.close()
    with log.open("rb") as stream:
        return SandboxResult(code, stream.read(MAX_READ), stopped)


def _wait(process: subprocess.Popen[bytes], timeout: float, log: Path,
          end_when: Callable[[bytes], bool] | None) -> tuple[int | None, str | None]:
    deadline, seen = time.monotonic() + timeout, -1
    longest = min(0.2 if end_when else timeout, POLL_SECONDS if is_watched() else timeout)
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return None, "TIMEOUT"
        try:
            return process.wait(min(left, longest)), None
        except subprocess.TimeoutExpired:
            if stop_reason() is not None:
                return None, "STOPPED"
            if end_when is not None and (size := log.stat().st_size) != seen:
                seen = size
                with log.open("rb") as stream:
                    if end_when(stream.read(MAX_READ)):
                        return None, "ENDED_BY_CALLER"


def _adopt_orphans() -> set[int]:
    """On Linux, let every process whose parent ends below this one become its child, so that leaving the process group
    or the session is no way out. Returns the children that exist already and are not this call's.

    Only for the command line, which does one thing at a time: a child started elsewhere meanwhile would be ended too."""
    if sys.platform == "win32":
        return set()
    if not sys.platform.startswith("linux"):
        raise FactoryError("PLATFORM_CANNOT_CONTAIN_AGENTS")
    if ctypes.CDLL(None, use_errno=True).prctl(_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        raise FactoryError("AGENT_START_FAILED")
    return {child.pid for child in psutil.Process().children()}


def _end_descendants(others: set[int]) -> None:
    deadline = time.monotonic() + 10
    while True:
        mine = [child for child in psutil.Process().children() if child.pid not in others]
        left = [item for child in mine for item in (child, *_below(child))]
        for item in left:
            try:
                item.kill()
            except psutil.NoSuchProcess:
                continue
        psutil.wait_procs(mine, timeout=0.05)  # also reaps them
        if not left:
            return
        if time.monotonic() > deadline:
            raise FactoryError("AGENT_PROCESSES_SURVIVED")


def _below(child: psutil.Process) -> list[psutil.Process]:
    try:
        return list(child.children(recursive=True))
    except psutil.NoSuchProcess:
        return []


def _end(process: subprocess.Popen[bytes], job: EndsWithParent | None, others: set[int]) -> None:
    if job:
        job.close()  # ends everything in it
    elif sys.platform != "win32":
        for _ in range(50):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                break
            process.poll()
            time.sleep(0.02)
    if process.poll() is None:
        process.kill()
    process.wait(10)
    if sys.platform.startswith("linux"):
        _end_descendants(others)


def end_all_children() -> None:
    """For a process that must end now: nothing it started outlives it. On Windows the job objects do that."""
    if sys.platform.startswith("linux"):
        _end_descendants(set())
