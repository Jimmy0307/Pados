# SPDX-License-Identifier: AGPL-3.0-only
"""Only one process changes the databases of an installation at a time, also when its caller was killed.

Two locks, both given back by the operating system when their owner dies:

* ``state/data-work``: a command that saves, migrates, restores or exchanges databases;
* ``state/migration``: the Alembic process that such a command starts. It outlives a killed command, so whoever comes
  next first ends its database session and waits until it is gone (``settle``).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.install.backup_errors import BackupError

BUSY = "DATABASE_WORK_RUNS"
_WAIT_SECONDS = 30.0
_SETTLE_SECONDS = 120.0
_MIGRATION_SECONDS = 600


def _migration_lock() -> Path | None:
    """A checkout has no ``PADOS_HOME``: there the developer sees to it."""
    home = os.environ.get("PADOS_HOME", "").strip()
    return Path(home) / "state" / "migration" if home else None


@contextmanager
def changing(home: Path, *, wait: float = _WAIT_SECONDS) -> Iterator[None]:
    lock = store_lock(home / "state" / "data-work", timeout=wait)
    try:
        lock.__enter__()
    except StoreLockTimeout:
        raise BackupError(BUSY) from None
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def settle(settings: Settings, databases: list[str]) -> None:
    """Call it inside ``changing``: a migration that still runs has lost its command, so nobody would hear of its result."""
    path = _migration_lock()
    if path is None:
        return
    deadline = time.monotonic() + _SETTLE_SECONDS
    while True:
        try:
            with store_lock(path, timeout=0.0):
                return
        except StoreLockTimeout:
            if time.monotonic() > deadline:
                raise BackupError("MIGRATION_STILL_RUNS") from None
        for name in databases:
            disconnect(settings, name)
        time.sleep(0.5)


def disconnect(settings: Settings, name: str) -> None:
    from pados.install import backup_targets

    if not backup_targets.NAME.fullmatch(name):
        raise BackupError("RESTORE_DATABASE_NAME_INVALID")
    backup_targets.query(settings, "postgres", "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE "
                         f"datname = '{name}' AND usename = current_user AND pid <> pg_backend_pid()")


def migrate(base: Path, graph: str, revision: str, database: str) -> subprocess.CompletedProcess[str]:
    """Alembic in a process of its own. It begins only when it holds its lock *and* this process still lives."""
    lock = _migration_lock()
    command = [sys.executable, "-B", "-m", "pados.install.data_work", str(lock or ""), str(base / graph), revision]
    process = subprocess.Popen(command, cwd=base, env={**os.environ, "PADOS_DB_NAME": database, "PYTHONIOENCODING": "utf-8"}, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    assert process.stdout is not None
    watchdog = threading.Timer(_READY_SECONDS, process.kill)  # a program that never says it is ready
    watchdog.daemon = True
    watchdog.start()
    ready = process.stdout.readline() == _READY
    watchdog.cancel()
    try:
        output, problems = process.communicate(_GO if ready else None, timeout=_MIGRATION_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        output, problems = process.communicate()
        problems += "\nMIGRATION_TIMEOUT"
    return subprocess.CompletedProcess(command, process.returncode, output, problems)


_READY, _GO = "READY\n", "go\n"
_READY_SECONDS = 300


def _child(lock: str, graph: str, revision: str) -> int:
    from alembic.config import main as alembic

    def work() -> int:
        sys.stdout.write(_READY)
        sys.stdout.flush()
        if sys.stdin.readline() != _GO:  # the command that started this process is gone
            return 1
        alembic(argv=["-c", graph, "upgrade", revision])
        return 0

    if not lock:
        return work()
    with store_lock(Path(lock), timeout=0.0):
        return work()


if __name__ == "__main__":
    raise SystemExit(_child(*sys.argv[1:]))
