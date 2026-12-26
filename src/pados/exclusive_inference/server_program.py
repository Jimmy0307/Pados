# SPDX-License-Identifier: AGPL-3.0-only
"""Ask the configured server program a question (``--help``, ``--list-devices``) and get its short answer.

This also happens while programs of the person are paused, so it must end: the time limit counts for the program and for
everything it started, and no more than ``MAX_ANSWER_BYTES`` is kept. It is no sandbox: the person configured this program.
On Linux a child that leaves the process group lives on; it does not hold the answer.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO

from pados.execution.windows_job import ContainmentError, EndsWithParent

MAX_ANSWER_BYTES = 2**20
_SUSPENDED = 0x4
_LAST_WORDS_SECONDS = 2.0  # for the rest of the output after the program ended


class _Answer:
    def __init__(self, source: IO[bytes]) -> None:
        self.text, self.too_long = b"", False
        self._source = source
        self.reader = threading.Thread(target=self._read, name="pados-server-answer", daemon=True)
        self.reader.start()

    def _read(self) -> None:
        try:
            while part := os.read(self._source.fileno(), 65536):
                if len(self.text) + len(part) > MAX_ANSWER_BYTES:
                    self.too_long = True
                    return
                self.text += part
        except (OSError, ValueError):
            return  # the output was closed: what came until then is the answer


def _end(process: subprocess.Popen[bytes], job: EndsWithParent | None) -> None:
    if job is not None:
        job.close()  # ends everything in it
    elif sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if process.poll() is None:
        process.kill()


def ask_program(argv: Sequence[str], *, env: Mapping[str, str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    """Like ``subprocess.run``, but the limits hold for the whole tree. Raises ``OSError`` or ``SubprocessError``."""
    until = time.monotonic() + timeout
    try:
        job = EndsWithParent() if os.name == "nt" else None
    except ContainmentError as exc:
        raise subprocess.SubprocessError(str(exc)) from None
    flags = 0 if job is None else _SUSPENDED | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.Popen(list(argv), env=dict(env), cwd=str(Path(argv[0]).parent), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags,
                                   start_new_session=job is None)
    except OSError:
        if job is not None:
            job.close()
        raise
    assert process.stdout is not None
    try:
        if job is not None:
            job.adopt(process.pid)
        answer = _Answer(process.stdout)
        while process.poll() is None and not answer.too_long:
            if time.monotonic() > until:
                raise subprocess.TimeoutExpired(list(argv), timeout)
            answer.reader.join(0.02)
            if not answer.reader.is_alive():
                time.sleep(0.02)
    except ContainmentError as exc:
        raise subprocess.SubprocessError(str(exc)) from None
    finally:
        _end(process, job)
        process.wait(10)
    answer.reader.join(_LAST_WORDS_SECONDS)
    if answer.too_long:
        raise subprocess.SubprocessError("ANSWER_TOO_LONG")
    if not answer.reader.is_alive():
        process.stdout.close()
    return subprocess.CompletedProcess(list(argv), process.returncode, answer.text)
