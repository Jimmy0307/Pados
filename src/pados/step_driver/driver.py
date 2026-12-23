# SPDX-License-Identifier: AGPL-3.0-only
"""The server-side step driver: it calls the governed step of every run that a person started in the Control Center.

What it may do is one thing, ``step_loop``. It approves nothing, starts nothing and resumes nothing. A loop that is
not RUNNING (paused, waiting for a person, blocked, finished) is not in its list, and every step still checks the
approval, the scope and the limits itself.

- Only loops whose recorded starting owner is the Control Center's. A loop that a terminal or a named worker started
  belongs to them.
- One driver for each loop, also with two server processes: a PostgreSQL advisory lock, held for the time it steps. The
  loop's own lease is taken and renewed by the step as before, so a named worker that holds the lease is never
  overridden (``LOOP_LEASE_HELD``) and the driver tries again later.
- A step that is refused or fails is tried again after a growing pause, and is shown as STALLED after some failures.
- Stopping the server ends the running command or model call; a model job goes back to its queue. The next server finds
  the loop RUNNING and goes on.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.config import artifact_root
from pados.db import get_engine
from pados.logging_config import get_logger
from pados.operability.context import error_code_of
from pados.operability.health import CheckStatus, DependencyCheck
from pados.operability.stop_signal import SERVER_STOPPING, StepStopped
from pados.project_knowledge.background import WorkerPool
from pados.step_driver.run_watch import SessionFactory, step_loop
from pados.work_management.runs import STARTED_BY

_LOG = get_logger("pados.step_driver")
SCAN_SECONDS = 1.0
SCAN_RETRY_MAX = 60.0
WAIT_FOR_JOB_SECONDS = 3.0
RETRY_FIRST, RETRY_MAX = 2.0, 120.0
STALLED_AFTER = 6
STEPS_PER_TURN = 20
STOP_WAIT_SECONDS = 10.0
SILENT_SECONDS = 90.0

_DRIVABLE = text("""
    SELECT l.id::text AS id, l.current_iteration FROM task_loops l
    WHERE l.status = 'RUNNING' AND (
      SELECT payload_json->>'owner' FROM task_loop_events
      WHERE loop_id = l.id AND event_type = 'LOOP_STARTED' ORDER BY sequence_number DESC LIMIT 1) = :owner
    ORDER BY l.started_at, l.id LIMIT 200""")
_OWNER = text("SELECT payload_json->>'owner' FROM task_loop_events WHERE loop_id = CAST(:id AS uuid) "
              "AND event_type = 'LOOP_STARTED' ORDER BY sequence_number DESC LIMIT 1")
_POSITION = text("SELECT status, current_iteration FROM task_loops WHERE id = CAST(:id AS uuid)")
_LOCK = text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))")


@dataclass(frozen=True)
class Driving:
    """What the driver does with one loop. ``state``: STEPPING, WAITING, OTHER_PROCESS, RETRYING or STALLED."""

    loop_id: str
    state: str
    failures: int = 0
    code: str | None = None
    at: str = ""
    next_try: float = 0.0


Step = Callable[..., dict[str, Any]]


@contextmanager
def _sole_driver(engine: Engine, loop_id: str) -> Iterator[bool]:
    """True while this process alone drives the loop. The lock ends with the connection, also when the process dies."""
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        yield bool(connection.execute(_LOCK, {"key": f"pados:loop-driver:{loop_id}"}).scalar_one())
    finally:
        connection.invalidate()
        connection.close()


class StepDriver:
    def __init__(self, settings: Any, session_factory: SessionFactory, *, step: Step = step_loop,
                 engine_factory: Callable[[Any], Engine] = get_engine, scan_seconds: float = SCAN_SECONDS) -> None:
        self._settings, self._sessions, self._step = settings, session_factory, step
        self._engine_factory, self._scan_seconds = engine_factory, scan_seconds
        self.workers = int(settings.step_driver_workers)
        self.enabled = bool(settings.step_driver_enabled)
        self._stopping, self._change = threading.Event(), threading.Condition()
        self._loops: dict[str, Driving] = {}
        self._engine: Engine | None = None
        self._pool: WorkerPool | None = None
        self._scanner: threading.Thread | None = None
        self._scanned: float | None = None
        self._error: str | None = None

    # --- life ---------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if not self.enabled or self._scanner is not None:
            return
        self._engine = self._engine_factory(self._settings)
        self._pool = WorkerPool(self.workers, "pados-step-driver")
        self._scanner = threading.Thread(target=self._scan, name="pados-step-driver-scan", daemon=True)
        self._scanner.start()
        _LOG.debug("step_driver.started", workers=self.workers)

    def stop(self, wait_seconds: float = STOP_WAIT_SECONDS) -> None:
        """Start nothing more, end what runs now, and wait for it a bounded time."""
        self._stopping.set()
        if self._scanner is None or self._pool is None or self._engine is None:
            return
        dropped = {values[0] for values in self._pool.stop()}
        with self._change:
            for loop_id in dropped:
                self._loops.pop(loop_id, None)
            self._change.notify_all()
            finished = self._change.wait_for(lambda: not self._busy(), timeout=wait_seconds)
        self._scanner.join(max(0.1, self._scan_seconds))
        if finished:
            self._engine.dispose()
        # /health/ready and the monitor show its state; only a stop that did not end in time is worth a line.
        (_LOG.debug if finished else _LOG.warning)("step_driver.stopped", finished=finished)

    def _busy(self) -> list[str]:
        return [loop_id for loop_id, item in self._loops.items() if item.state == "STEPPING"]

    # --- finding work -------------------------------------------------------------------------------------------------
    def _scan(self) -> None:
        pause = self._scan_seconds
        while not self._stopping.is_set():
            try:
                self._look()
                pause = self._scan_seconds
            except Exception as exc:  # noqa: BLE001 - the database may be away; the scan must outlive every failure
                self._error = "DATABASE_UNAVAILABLE" if isinstance(exc, SQLAlchemyError) else "SCAN_FAILED"
                _LOG.warning("step_driver.scan_failed", error_type=type(exc).__name__)
                pause = min(SCAN_RETRY_MAX, pause * 2)
            self._stopping.wait(pause)

    def _look(self) -> None:
        assert self._engine is not None and self._pool is not None
        with self._engine.connect() as connection:
            running = [str(row.id) for row in connection.execute(_DRIVABLE, {"owner": STARTED_BY})]
        with self._change:
            self._loops = {key: item for key, item in self._loops.items() if key in running or item.state == "STEPPING"}
            now, room = time.monotonic(), self.workers - len(self._busy())
            due = [key for key in running if (item := self._loops.get(key)) is None
                   or (item.state != "STEPPING" and item.next_try <= now)]
            chosen = due[:max(0, room)]
            for key in chosen:
                known = self._loops.get(key) or Driving(key, "STEPPING")
                self._loops[key] = replace(known, state="STEPPING", at=_now())
            self._scanned, self._error = now, None
        for key in chosen:
            if not self._stopping.is_set():
                self._pool.submit(self._drive, key)

    # --- one loop -----------------------------------------------------------------------------------------------------
    def _drive(self, loop_id: str) -> None:
        """One turn. Whatever happens, the loop leaves the STEPPING state."""
        assert self._engine is not None
        after: Driving | None = None
        try:
            with _sole_driver(self._engine, loop_id) as alone:
                after = self._turn(loop_id) if alone else self._later(loop_id, "OTHER_PROCESS", WAIT_FOR_JOB_SECONDS)
        except StepStopped as stopped:
            after = None if stopped.code == SERVER_STOPPING else self._later(loop_id, "WAITING", RETRY_FIRST)
        except Exception as exc:  # noqa: BLE001 - every refusal is shown with its code and tried again later
            after = self._failed(loop_id, error_code_of(exc))
        finally:
            with self._change:
                if after is None:
                    self._loops.pop(loop_id, None)
                else:
                    self._loops[loop_id] = after
                self._change.notify_all()

    def _turn(self, loop_id: str) -> Driving | None:
        """Step until the loop stops, waits, or has had its turn. None: nothing to remember about it."""
        for _ in range(STEPS_PER_TURN):
            status, iteration = self._position(loop_id)
            if status != "RUNNING" or self._stopping.is_set():
                return None
            result = self._step(self._settings, loop_id=loop_id, artifact_root=artifact_root(self._settings),
                                idempotency_key=f"step-driver:{loop_id}:{iteration + 1}",
                                session_factory=self._sessions, engine=self._engine, stopping=self._stopping)
            if result.get("decision") == "WAIT_FOR_JOB":
                return self._later(loop_id, "WAITING", WAIT_FOR_JOB_SECONDS)
            if self._position(loop_id) == (status, iteration):
                return self._failed(loop_id, "STEP_MADE_NO_PROGRESS")
        return None

    def _position(self, loop_id: str) -> tuple[str, int]:
        assert self._engine is not None
        with self._engine.connect() as connection:
            row = connection.execute(_POSITION, {"id": loop_id}).one()
        return str(row.status), int(row.current_iteration)

    def _later(self, loop_id: str, state: str, seconds: float) -> Driving:
        return Driving(loop_id, state, at=_now(), next_try=time.monotonic() + seconds)

    def _failed(self, loop_id: str, code: str) -> Driving:
        with self._change:
            failures = (known.failures if (known := self._loops.get(loop_id)) else 0) + 1
        _LOG.warning("step_driver.step_refused", error_code=code, failures=failures)
        pause = min(RETRY_MAX, RETRY_FIRST * 2 ** (failures - 1))
        return replace(self._later(loop_id, "STALLED" if failures >= STALLED_AFTER else "RETRYING", pause),
                       failures=failures, code=code)

    # --- what people see ----------------------------------------------------------------------------------------------
    def state(self) -> str:
        if not self.enabled:
            return "OFF"
        if self._scanner is None:
            return "NOT_STARTED"
        if self._stopping.is_set() or not self._scanner.is_alive():
            return "STOPPED"
        silent = self._scanned is None or time.monotonic() - self._scanned > SILENT_SECONDS
        return "TROUBLE" if self._error or (silent and self._scanned is not None) else "WORKING"

    def view(self) -> dict[str, Any]:
        """For the monitor. PROJECTION ONLY."""
        with self._change:
            loops = [{"loop_id": item.loop_id, "state": item.state, "failures": item.failures, "code": item.code,
                      "at": item.at} for item in self._loops.values()]
        state = self.state()
        return {"state": state, "drives": state in {"WORKING", "TROUBLE"}, "workers": self.workers,
                "error": self._error, "loops": loops}

    def about(self, session: Session, loop_id: str) -> dict[str, Any]:
        """For the page of one run. ``drives`` False: this server does not step it, so the page may."""
        with self._change:
            item = self._loops.get(loop_id)
        drives = self.state() in {"WORKING", "TROUBLE"} and session.execute(
            _OWNER, {"id": loop_id}).scalar_one_or_none() in {None, STARTED_BY}
        return {"drives": drives, "state": item.state if item else None, "code": item.code if item else None}

    def health(self) -> DependencyCheck:
        """Optional: without the driver the page steps the runs, so its absence never makes the server unready."""
        view = self.view()
        stalled = any(item["state"] == "STALLED" for item in view["loops"])
        status, reason = {
            "OFF": (CheckStatus.NOT_CONFIGURED, "STEP_DRIVER_OFF"),
            "NOT_STARTED": (CheckStatus.NOT_CONFIGURED, "STEP_DRIVER_NOT_STARTED"),
            "STOPPED": (CheckStatus.DEGRADED, "STEP_DRIVER_STOPPED"),
            "TROUBLE": (CheckStatus.DEGRADED, str(view["error"] or "STEP_DRIVER_SILENT")),
        }.get(view["state"], (CheckStatus.DEGRADED, "STEP_DRIVER_RUN_STALLED") if stalled else (CheckStatus.OK, None))
        return DependencyCheck(name="step_driver", required=False, status=status, reason=reason)


def _now() -> str:
    return datetime.now(UTC).isoformat()
