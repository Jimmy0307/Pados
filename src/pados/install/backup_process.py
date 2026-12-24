# SPDX-License-Identifier: AGPL-3.0-only
"""The PostgreSQL client programs, and pipes to them, so that an encrypted backup never puts a dump on the disk.

Only custom-format dumps go through a pipe. On Windows the programs treat an SQL script on a pipe as text and change
its line ends, so a script is always a file. A program that must not finish (its input failed halfway) is killed: an
early end of input could look like a complete one.
"""
from __future__ import annotations

import errno
import os
import subprocess
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from pados.config import Settings
from pados.install.backup_errors import BackupError
from pados.operability.host_program import find_program

READ_BYTES = 1024 * 1024
_TIMEOUT = 3600
_WINDOWS_DISK_FULL = frozenset({39, 112})


def disk_code(error: OSError, otherwise: str) -> str:
    """``DISK_FULL`` when that is the reason, because then the operator can do something about it."""
    full = error.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)} or (
        getattr(error, "winerror", None) in _WINDOWS_DISK_FULL)
    return "DISK_FULL" if full else otherwise


def _own_programs() -> str | None:
    """The programs of the private PostgreSQL, when this installation has one; otherwise those on ``PATH``."""
    from pados.install import local_postgres

    if os.environ.get(local_postgres.MANAGED_KEY, "").casefold() != "true":
        return None
    try:
        return str(local_postgres.component().bin)
    except local_postgres.PostgresError:
        return None


def readable(path: Path) -> str:
    """The path of a file for these programs, which on Windows know only the characters of the system's code page."""
    from pados.install import local_postgres

    try:
        return local_postgres.usable_path(path)
    except local_postgres.PostgresError:
        raise BackupError("BACKUP_PATH_NOT_SUPPORTED") from None


@dataclass(frozen=True)
class Tools:
    """The PostgreSQL client programs; their major version must not be older than the server's."""

    directory: str | None = None

    def path(self, name: str) -> str:
        # The operator named the folder, so a relative one or the current one counts too.
        found = find_program(name, path=str(Path(self.directory).absolute()) if self.directory else _own_programs())
        if found is None:
            raise BackupError("POSTGRES_CLIENT_TOOLS_NOT_FOUND")
        return found

    def _call(self, settings: Settings, name: str, arguments: Sequence[str]) -> tuple[list[str], dict[str, str]]:
        argv = [self.path(name), "--host", settings.db_host, "--port", str(settings.db_port),
                "--username", settings.db_user, "--no-password", *arguments]
        # Only a configured password is handed over; the built-in development default is never tried.
        secret = {"PGPASSWORD": settings.db_password} if "db_password" in settings.model_fields_set else {}
        return argv, {**os.environ, **secret}

    def run(self, settings: Settings, name: str, arguments: Sequence[str]) -> str:
        argv, environment = self._call(settings, name, arguments)
        try:
            done = subprocess.run(argv, env=environment, capture_output=True, text=True, errors="replace",
                                  check=False, timeout=_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            raise BackupError(f"{name.upper()}_FAILED") from None
        if done.returncode != 0:
            raise BackupError(f"{name.upper()}_FAILED")
        return done.stdout

    def output(self, settings: Settings, name: str, arguments: Sequence[str]) -> Iterator[bytes]:
        """What the program writes. It raises after the last block when the program failed."""
        with self._running(settings, name, arguments, feeds=False) as process:
            assert process.stdout is not None
            while block := process.stdout.read(READ_BYTES):
                yield block
            _finish(process, name)

    def feed(self, settings: Settings, name: str, arguments: Sequence[str], blocks: Iterable[bytes]) -> None:
        """Give the program its whole input, then wait for success."""
        with self._running(settings, name, arguments, feeds=True) as process:
            assert process.stdin is not None
            for block in blocks:
                try:
                    process.stdin.write(block)
                except OSError:
                    raise BackupError(f"{name.upper()}_FAILED") from None
            try:
                process.stdin.close()
            except OSError:
                raise BackupError(f"{name.upper()}_FAILED") from None
            _finish(process, name)

    @contextmanager
    def _running(self, settings: Settings, name: str, arguments: Sequence[str], *,
                 feeds: bool) -> Iterator[subprocess.Popen[bytes]]:
        argv, environment = self._call(settings, name, arguments)
        try:
            process = subprocess.Popen(argv, env=environment, stderr=subprocess.DEVNULL,
                                       stdin=subprocess.PIPE if feeds else subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL if feeds else subprocess.PIPE)
        except OSError:
            raise BackupError(f"{name.upper()}_FAILED") from None
        watchdog = threading.Timer(_TIMEOUT, process.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            yield process
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()
            process.wait()
            _close(process.stdin or process.stdout)


def _finish(process: subprocess.Popen[bytes], name: str) -> None:
    if process.wait() != 0:  # the watchdog bounds this wait
        raise BackupError(f"{name.upper()}_FAILED")


def _close(pipe: IO[bytes] | None) -> None:
    try:
        if pipe is not None:
            pipe.close()
    except OSError:  # the program ended first; its exit code tells the outcome
        return
