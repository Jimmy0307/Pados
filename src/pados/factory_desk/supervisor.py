# SPDX-License-Identifier: AGPL-3.0-only
"""Works on the factory runs that a person started from the page, one process for each, and starts again after a restart.

What it may do is one thing: start ``pados.dev_factory.supervised`` for a run whose ``control.json`` says RUN. The run was
approved at a terminal, and that process checks the approval, the lock and every limit itself.

- One worker for each run, whoever starts it: the run's own lock. A second one is refused (``RUN_ALREADY_ACTIVE``), shown
  as OTHER_PROCESS and tried again later.
- One run at a time in this server. Agents and checks need the computer; the others wait in line and say so.
- When the server stops, the lifeline of each process closes and it ends its work. The wish RUN stays in the file, so
  the next server goes on. When a run ends by itself, the wish is taken back: a person starts it again, or not.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import psutil  # type: ignore[import-untyped]  # no stubs are pinned

from pados.config import Settings, get_settings
from pados.dev_factory import control
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.project_level import UNREADABLE
from pados.dev_factory.supervised import RUN_ID, handover
from pados.logging_config import get_logger

_LOG = get_logger("pados.factory_desk.supervisor")
SCAN_SECONDS = 1.0
AT_ONCE = 1
OTHER_PROCESS_SECONDS = 5.0
DATABASE_SECONDS = 30.0
RETRY_FIRST = 5.0
GIVE_UP_AFTER = 3
STOP_SECONDS = 180.0  # the proof of a boundary is never cut short, so an asked stop can take this long
SHUTDOWN_SECONDS = 20.0
PROCESS_FAILED = "RUN_PROCESS_FAILED"
_SECRET_WORDS = ("PASSWORD", "TOKEN", "SECRET", "KEY", "COOKIE", "CREDENTIAL", "DATABASE_URL")
PROGRAM = ("-m", "pados.dev_factory.supervised")
Spawn = Callable[[Path], "subprocess.Popen[bytes]"]


@dataclass(frozen=True)
class Watched:
    """``state``: WORKING, STOPPING, QUEUED, OTHER_PROCESS, NO_DATABASE or RETRYING."""

    state: str
    revision: int = 0
    process: subprocess.Popen[bytes] | None = None
    failures: int = 0
    next_try: float = 0.0
    stop_seen: float | None = None


def _environment() -> dict[str, str]:
    """What the server holds as a secret is not in the environment of a run. The one that a run needs comes with ``spawn``."""
    return {key: value for key, value in os.environ.items() if not any(word in key.upper() for word in _SECRET_WORDS)}


def spawn(directory: Path, settings: Settings | None = None) -> subprocess.Popen[bytes]:
    """The process reads the project's level before every dispatch, so it is told where the database is
    and what else a run reads. That goes through
    its standard input and not into its environment, where a program it starts could inherit it."""
    flags, directory = 0, directory.resolve()
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    process = subprocess.Popen([sys.executable, "-P", *PROGRAM, directory.name], cwd=directory,
                               env={**_environment(), "PADOS_HOME": str(directory.parent.parent)}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               creationflags=flags, start_new_session=sys.platform != "win32")
    assert process.stdin is not None
    try:
        process.stdin.write(handover(settings or get_settings()))
        process.stdin.flush()
    except OSError:  # it ended already; the next look says why
        _LOG.warning("factory_supervisor.process_took_no_input")
    return process


def _end(process: subprocess.Popen[bytes]) -> None:
    """End a process that did not end by itself, with everything below it."""
    try:
        below = psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        below = []
    process.kill()
    for item in below:
        try:
            item.kill()
        except psutil.NoSuchProcess:
            continue
    process.wait(10)


def _answer(process: subprocess.Popen[bytes]) -> dict[str, Any] | None:
    assert process.stdout is not None and process.stdin is not None
    with process.stdout as stream:
        raw = stream.read(4096)
    try:
        process.stdin.close()
        found = json.loads(raw)
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and process.returncode == 0 else None


class FactorySupervisor:
    def __init__(self, root: Callable[[], Path | None], *, enabled: bool = True, start_process: Spawn = spawn,
                 scan_seconds: float = SCAN_SECONDS) -> None:
        self._root, self.enabled, self._spawn, self._scan_seconds = root, enabled, start_process, scan_seconds
        self._stopping, self._lock = threading.Event(), threading.Lock()
        self._runs: dict[str, Watched] = {}
        self._thread: threading.Thread | None = None
        self._error: str | None = None

    # --- life ---------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._scan, name="pados-factory-supervisor", daemon=True)
        self._thread.start()

    def stop(self, wait_seconds: float = SHUTDOWN_SECONDS) -> None:
        self._stopping.set()
        if self._thread is None:
            return
        self._thread.join(self._scan_seconds + 5)
        with self._lock:
            working = [item.process for item in self._runs.values() if item.process is not None]
        for process in working:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except OSError:
                    continue
        deadline = time.monotonic() + wait_seconds
        for process in working:
            try:
                process.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                _LOG.warning("factory_supervisor.run_ended_hard")
                _end(process)

    def _scan(self) -> None:
        while not self._stopping.wait(self._scan_seconds):
            try:
                self.look()
                self._error = None
            except Exception as exc:  # noqa: BLE001 - the disk may be away; the scan must outlive every failure
                self._error = "FACTORY_FILES_UNAVAILABLE"
                _LOG.warning("factory_supervisor.scan_failed", error_type=type(exc).__name__)

    # --- one look -----------------------------------------------------------------------------------------------------
    def _wishes(self, root: Path) -> dict[str, control.Control]:
        """Runs somebody asked something of. A file that can not be read starts nothing."""
        found = {}
        for path in root.glob("*/control.json") if root.is_dir() else ():
            if RUN_ID.fullmatch(path.parent.name):
                try:
                    found[path.parent.name] = control.read(path.parent)
                except FactoryError:
                    continue
        return found

    def look(self) -> None:
        root = self._root()
        if root is None:
            return
        with self._lock:
            wishes = self._wishes(root)
            for run_id, item in list(self._runs.items()):
                if item.process is not None:
                    self._follow(root / run_id, item, wishes.get(run_id, control.Control()))
            wanted = sorted((run_id for run_id, wish in wishes.items() if self._asked(root / run_id, wish)),
                            key=lambda run_id: wishes[run_id].at)
            self._runs = {run_id: item for run_id, item in self._runs.items() if run_id in wanted or item.process}
            for run_id in wanted:
                self._start(root / run_id)

    def _asked(self, directory: Path, wish: control.Control) -> bool:
        # Read again: following an ended process may have taken the wish back.
        return wish.wanted == control.RUN and control.read(directory).wanted == control.RUN

    def _start(self, directory: Path) -> None:
        known = self._runs.get(directory.name)
        if known is not None and (known.process is not None or known.next_try > time.monotonic()):
            return
        if sum(item.process is not None for item in self._runs.values()) >= AT_ONCE:
            self._runs[directory.name] = replace(known or Watched("QUEUED"), state="QUEUED")
            return
        revision = control.read(directory).revision
        try:
            process = self._spawn(directory)
        except OSError:
            self._failed(directory, replace(known or Watched("RETRYING"), revision=revision))
            return
        self._runs[directory.name] = Watched("WORKING", revision, process, known.failures if known else 0)

    def _follow(self, directory: Path, item: Watched, wish: control.Control) -> None:
        assert item.process is not None
        if item.process.poll() is not None:
            self._ended(directory, item)
        elif wish.wanted in (control.STOP, control.DISCARDED):
            seen = item.stop_seen or time.monotonic()
            self._runs[directory.name] = replace(item, state="STOPPING", stop_seen=seen)
            if time.monotonic() - seen > STOP_SECONDS:
                _end(item.process)
        elif item.stop_seen or wish.revision != item.revision:  # started again before the process noticed the stop
            self._runs[directory.name] = replace(item, state="WORKING", revision=wish.revision, stop_seen=None)

    def _ended(self, directory: Path, item: Watched) -> None:
        assert item.process is not None
        answer = _answer(item.process) or {}
        code, now = str(answer.get("code") or ""), time.monotonic()
        if answer.get("outcome") == "ENDED":
            del self._runs[directory.name]
            if not answer.get("stopped_by"):  # a stopped run is as the person left it: STOP, or RUN again
                control.want(directory, control.NONE, only_if=item.revision)
        elif code == "RUN_ALREADY_ACTIVE":
            self._runs[directory.name] = Watched("OTHER_PROCESS", item.revision, next_try=now + OTHER_PROCESS_SECONDS)
        elif code == UNREADABLE:  # after a restart the database can come later than this server; nothing was sent
            self._runs[directory.name] = Watched("NO_DATABASE", item.revision, next_try=now + DATABASE_SECONDS)
        elif code:  # a closed refusal stays true until a person does something about it
            del self._runs[directory.name]
            control.want(directory, control.NONE, code=code[:80], only_if=item.revision)
        else:
            self._failed(directory, item)

    def _failed(self, directory: Path, item: Watched) -> None:
        """The process died or never began. An interrupted attempt already counts, so this cannot repeat one for ever."""
        failures = item.failures + 1
        _LOG.warning("factory_supervisor.process_failed", failures=failures)
        if failures >= GIVE_UP_AFTER:
            self._runs.pop(directory.name, None)
            control.want(directory, control.NONE, code=PROCESS_FAILED, only_if=item.revision)
        else:
            self._runs[directory.name] = Watched("RETRYING", item.revision, failures=failures,
                                                 next_try=time.monotonic() + RETRY_FIRST * 2 ** (failures - 1))

    # --- what people see ----------------------------------------------------------------------------------------------
    def state(self) -> str:
        if not self.enabled:
            return "OFF"
        if self._thread is None:
            return "NOT_STARTED"
        if self._stopping.is_set() or not self._thread.is_alive():
            return "STOPPED"
        return "TROUBLE" if self._error else "WORKING"

    def about(self, run_id: str) -> str | None:
        """What this server does with one run now, or None."""
        with self._lock:
            item = self._runs.get(run_id)
        return item.state if item else None
