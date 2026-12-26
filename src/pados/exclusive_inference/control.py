# SPDX-License-Identifier: AGPL-3.0-only
"""Pausing and resuming permitted programs, with the state written down BEFORE each change.

The record is what makes this recoverable: after a crash, a reboot or a closed terminal, ``restore`` resumes exactly
the processes this mode paused (same pid, creation time and executable) and stops exactly the server it started.
"""
from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import psutil  # type: ignore[import-untyped]

from pados.connectivity.storage import atomic_write_json, read_json
from pados.exclusive_inference.config import ExclusiveError, program_key
from pados.exclusive_inference.inventory import ProcessFact
from pados.exclusive_inference.placement import Placement, read_placement
from pados.runtime_plane.process_start import process_start, same_process

STATE_SCHEMA = "pados.exclusive-inference.state.v1"
STATE_FILE = "active.json"
STOP_SECONDS = 20.0


@dataclass(frozen=True)
class Paused:
    pid: int
    created: float
    name: str
    executable: str
    outcome: str  # INTENDED, PAUSED, ALREADY_PAUSED, GONE, REFUSED, RESUMED, RESUME_FAILED


@dataclass(frozen=True)
class Served:
    """What the session's server was verified to serve. Recorded once it is ready, removed before it is stopped."""

    endpoint: str
    model: str  # the name the server lists
    model_path: str
    context_tokens: int
    projector: str | None = None
    placement: Placement | None = None  # where the model runs; unknown in records of older versions


@dataclass(frozen=True)
class SessionState:
    session_id: str
    started_at: str
    owner_pid: int
    owner_created: float
    paused: tuple[Paused, ...] = ()
    server_pid: int | None = None
    server_created: float | None = None
    served: Served | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"schema": STATE_SCHEMA, "session_id": self.session_id, "started_at": self.started_at,
                "owner": {"pid": self.owner_pid, "created": self.owner_created},
                "paused": [vars(item) for item in self.paused],
                "server": None if self.server_pid is None else {"pid": self.server_pid, "created": self.server_created},
                "served": None if self.served is None else {
                    **vars(self.served), "placement": self.served.placement and self.served.placement.as_dict()}}


def _served(item: Any) -> Served | None:
    if item is None:
        return None
    if not all(isinstance(item[name], str) for name in ("endpoint", "model", "model_path")):
        raise ValueError
    return Served(item["endpoint"], item["model"], item["model_path"], int(item["context_tokens"]),
                  item.get("projector"), read_placement(item.get("placement")))


def _parse(document: Any) -> SessionState:
    try:
        if document["schema"] != STATE_SCHEMA:
            raise ValueError
        server = document["server"]
        return SessionState(
            session_id=str(document["session_id"]), started_at=str(document["started_at"]),
            owner_pid=int(document["owner"]["pid"]), owner_created=float(document["owner"]["created"]),
            paused=tuple(Paused(int(item["pid"]), float(item["created"]), str(item["name"]), str(item["executable"]),
                                str(item["outcome"])) for item in document["paused"]),
            server_pid=None if server is None else int(server["pid"]),
            server_created=None if server is None else float(server["created"]),
            served=_served(document.get("served")))  # absent in records of an earlier version
    except (KeyError, TypeError, ValueError):
        raise ExclusiveError("EXCLUSIVE_STATE_UNREADABLE") from None


class StateStore:
    """The one active session of this machine account."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.path = directory / STATE_FILE

    def load(self) -> SessionState | None:
        if not self.path.exists():
            return None
        return _parse(read_json(self.path))

    def begin(self) -> SessionState:
        """Claim the machine; a session that is still recorded must be restored first."""
        self.directory.mkdir(parents=True, exist_ok=True)
        me = psutil.Process()
        state = SessionState(str(uuid4()), datetime.now(UTC).isoformat(), me.pid, process_start(me))
        claim = self.directory / f".claim-{state.session_id}.json"
        atomic_write_json(claim, state.as_dict())
        try:
            os.link(claim, self.path)  # complete or absent, and never over an existing record
        except FileExistsError:
            raise ExclusiveError("EXCLUSIVE_SESSION_ACTIVE") from None
        finally:
            claim.unlink(missing_ok=True)
        return state

    def save(self, state: SessionState) -> SessionState:
        atomic_write_json(self.path, state.as_dict())
        return state

    def finish(self, state: SessionState, receipt: dict[str, Any], *, complete: bool) -> Path:
        """Keep the receipt. The active record goes only once everything was put back."""
        target = self.directory / f"receipt-{state.session_id}.json"
        atomic_write_json(target, receipt)
        if complete:
            self.path.unlink(missing_ok=True)
        return target


def _same(pid: int, created: float) -> psutil.Process | None:
    """The live process with this pid AND start; None only when it is certainly gone.

    Any other ``psutil.Error`` (such as access denied) is raised: "cannot tell" is never treated as "gone".
    """
    return same_process(pid, created)


def owner_alive(state: SessionState) -> bool:
    try:
        return _same(state.owner_pid, state.owner_created) is not None
    except psutil.Error:
        return True


def _pause(item: Paused) -> Paused:
    try:
        process = _same(item.pid, item.created)
        if process is None:
            return replace(item, outcome="GONE")
        if program_key(process.exe()) != program_key(item.executable):
            return replace(item, outcome="REFUSED")
        if process.status() == psutil.STATUS_STOPPED:
            return replace(item, outcome="ALREADY_PAUSED")  # someone else paused it: it is not ours to resume
        process.suspend()
        return replace(item, outcome="PAUSED")
    except psutil.Error:
        return replace(item, outcome="REFUSED")


def pause_all(store: StateStore, state: SessionState, targets: Sequence[ProcessFact]) -> SessionState:
    for fact in targets:
        if fact.protection is not None or fact.executable is None:
            raise ExclusiveError("SUSPEND_TARGET_PROTECTED")
        intended = Paused(fact.pid, fact.created, fact.name, fact.executable, "INTENDED")
        state = store.save(replace(state, paused=(*state.paused, intended)))
        state = store.save(replace(state, paused=(*state.paused[:-1], _pause(intended))))
    return state


def _resume(item: Paused) -> Paused:
    if item.outcome not in {"INTENDED", "PAUSED", "RESUME_FAILED"}:
        return item
    try:
        process = _same(item.pid, item.created)
        if process is None:
            return replace(item, outcome="GONE")
        process.resume()  # always: a pause can take effect only after the state was read, and a running program is not changed by this
        return replace(item, outcome="RESUMED")
    except psutil.Error:
        return replace(item, outcome="RESUME_FAILED")


def stop_server(state: SessionState) -> str:
    """Stop the model server this mode started, and only that one."""
    if state.server_pid is None or state.server_created is None:
        return "NOT_STARTED"
    try:
        process = _same(state.server_pid, state.server_created)
        if process is None:
            return "ALREADY_GONE"
        process.terminate()
        try:
            process.wait(STOP_SECONDS)
            return "STOPPED"
        except psutil.TimeoutExpired:
            process.kill()
            return "KILLED"
    except psutil.NoSuchProcess:
        return "STOPPED"
    except psutil.Error:
        return "STOP_FAILED"


def server_alive(state: SessionState) -> bool:
    if state.server_pid is None or state.server_created is None:
        return False
    try:
        return _same(state.server_pid, state.server_created) is not None
    except psutil.Error:
        return False


def restore(store: StateStore, state: SessionState) -> tuple[SessionState, str, bool]:
    """Stop the server, then resume everything paused. True when nothing is left to put back."""
    try:
        if state.served is not None:  # no new call may choose a model that is about to end
            state = store.save(replace(state, served=None))
        server = stop_server(state)
    finally:  # an interrupted stop (a second Ctrl+C) must not leave the programs paused
        state = store.save(replace(state, paused=tuple(_resume(item) for item in state.paused)))
    complete = server != "STOP_FAILED" and all(item.outcome != "RESUME_FAILED" for item in state.paused)
    return state, server, complete
