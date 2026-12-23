# SPDX-License-Identifier: AGPL-3.0-only
"""A trusted program (an agent's command line) whose whole process tree is bounded and ends with the call.

Output goes to files, not pipes: a surviving child that still holds a pipe could otherwise keep the caller waiting
after the time limit. This is not a sandbox; code written by an agent runs only in ``sandbox``.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox.base import SandboxResult
from pados.execution.windows_job import ContainmentError, EndsWithParent

MAX_READ = 16 * 1024 * 1024
_SUSPENDED = 0x4


def trusted_program(name: str) -> str:
    """The program from an absolute PATH entry. Windows would look in the current directory first, and that may be a
    checkout somebody else wrote."""
    ends = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if sys.platform == "win32" else [""]
    here = Path.cwd()
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or not Path(folder).is_absolute() or Path(folder) == here:
            continue
        for end in ends:
            found = Path(folder) / (name + end.lower())
            if found.is_file() and os.access(found, os.X_OK):
                return str(found)
    raise FactoryError(f"{name.upper()}_NOT_INSTALLED")


def bounded(argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], data: bytes, timeout: float, logs: Path) -> SandboxResult:
    source, log = logs / "input", logs / "output"
    source.write_bytes(data)
    job = EndsWithParent() if sys.platform == "win32" else None
    flags = _SUSPENDED | getattr(subprocess, "CREATE_NO_WINDOW", 0) if job else 0
    try:
        with source.open("rb") as stdin, log.open("wb") as stdout:
            process = subprocess.Popen(list(argv), cwd=cwd, env=dict(env), stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL,
                                       creationflags=flags, start_new_session=job is None)
        try:
            if job:
                job.adopt(process.pid)
            code: int | None = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            _end(process, job)
    except (OSError, ContainmentError):
        raise FactoryError("AGENT_START_FAILED") from None
    finally:
        if job:
            job.close()
    with log.open("rb") as stream:
        return SandboxResult(code, stream.read(MAX_READ), None if code is not None else "TIMEOUT")


def _end(process: subprocess.Popen[bytes], job: EndsWithParent | None) -> None:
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
