# SPDX-License-Identifier: AGPL-3.0-only
"""What a browser may see of Exclusive Inference Mode: the check before a start, the session, and what to type.

Read only, and it stays so. Starting pauses programs of this computer and runs a program from a configuration file, so
it belongs to the person at the terminal, who sees the machine; a page on another device must not be able to do it.
Names of other people's or private programs are not listed: only the programs the owner's allowlist names and AI
runtimes are named, everything else is one number.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from typing import Any

from pados.connectivity.storage import read_json
from pados.exclusive_inference import control
from pados.exclusive_inference.config import ExclusiveError, load_config
from pados.exclusive_inference.live import config_file, session_store
from pados.exclusive_inference.session import Plan, plan

RUN, PLAN, STATUS, RESTORE = ("pados exclusive run --approve {plan_id}", "pados exclusive plan", "pados exclusive status",
                              "pados exclusive restore")
IDLE, STARTING, RUNNING, ENDING, NEEDS_RESTORE, UNREADABLE = ("IDLE", "STARTING", "RUNNING", "ENDING", "NEEDS_RESTORE",
                                                              "UNREADABLE")
FRESH_SECONDS = 10.0  # a check reads every process of the machine; pages that ask at the same time share one
_RECEIPT = ("session_id", "model", "started_at", "finished_at", "failure", "server", "restored", "recovered", "ready_seconds", "placement")


def shown_path(path: Path) -> str:
    """With ``~`` for the home folder, which would name the account."""
    try:
        return str(Path("~") / path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def _state(found: control.SessionState) -> str:
    if not control.owner_alive(found):
        return NEEDS_RESTORE
    if found.served is None:
        return STARTING if found.server_pid is None or control.server_alive(found) else ENDING
    return RUNNING if control.server_alive(found) else ENDING


def _last_receipt(directory: Path) -> dict[str, Any] | None:
    try:
        newest = max(directory.glob("receipt-*.json"), key=lambda item: item.stat().st_mtime, default=None)
        document = None if newest is None else read_json(newest)
    except (OSError, ValueError):
        return None
    if not isinstance(document, dict):
        return None
    return {**{key: document.get(key) for key in _RECEIPT},
            "paused": [{"name": item.get("name"), "outcome": item.get("outcome")} for item in document.get("paused") or []]}


def status_view() -> dict[str, Any]:
    store = session_store()
    base = {"last_receipt": _last_receipt(store.directory), "commands": {"plan": PLAN, "status": STATUS, "restore": RESTORE}}
    try:
        found = store.load()
    except (ExclusiveError, OSError, ValueError):
        return {"state": UNREADABLE, "session": None, **base}
    if found is None:
        return {"state": IDLE, "session": None, **base}
    served = found.served
    return {"state": _state(found), **base, "session": {
        "started_at": found.started_at, "model": served.model if served else None,
        "placement": served.placement.as_dict() if served and served.placement else None,
        "endpoint": served.endpoint if served else None, "context_tokens": served.context_tokens if served else None,
        "paused": [{"name": item.name, "outcome": item.outcome} for item in found.paused]}}


def _check(found: Plan) -> dict[str, Any]:
    known = [item for item in found.competitors if item.ai_runtime]
    others = [item for item in found.competitors if not item.ai_runtime]
    totals: dict[str, list[int]] = {}
    for item in known:
        entry = totals.setdefault(item.name, [0, 0])
        entry[0], entry[1] = entry[0] + 1, entry[1] + item.rss_mib
    return {"plan_id": found.plan_id, "ready": not found.refusals, "refusals": list(found.refusals),
            "resources": found.before.as_dict(), "memory": None if found.memory is None else found.memory.as_dict(),
            "devices": found.devices.as_dict(),
            "will_pause": [{"name": item.name, "rss_mib": item.rss_mib} for item in found.pause],
            "ai_runtimes": [{"name": name, "processes": count, "rss_mib": rss} for name, (count, rss) in sorted(totals.items())],
            "other_programs": {"processes": len(others), "rss_mib": sum(item.rss_mib for item in others)},
            "command": RUN.format(plan_id=found.plan_id) if not found.refusals else None}


class Preflight:
    """The same check as ``pados exclusive plan``, on the configuration at its fixed place."""

    def __init__(self, obstacle: Callable[[], str | None] = lambda: None) -> None:
        self._obstacle = obstacle
        self._lock = threading.Lock()
        self._last: tuple[float, dict[str, Any]] | None = None

    def view(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            if self._last is None or now - self._last[0] > FRESH_SECONDS:
                self._last = (now, self._read())
            return self._last[1]

    def _read(self) -> dict[str, Any]:
        path = config_file()
        base: dict[str, Any] = {"config_file": shown_path(path), "code": None, "configuration": None, "check": None}
        try:
            config = load_config(path)
        except ExclusiveError as exc:
            return {**base, "code": exc.code}
        runtime = config.runtime
        return {**base, "check": _check(plan(config, session_store(), obstacle=self._obstacle())), "configuration": {
            "model": PureWindowsPath(runtime.model).name, "runtime": PureWindowsPath(runtime.executable).name,
            "context_tokens": runtime.context_tokens, "port": runtime.port, "allowlisted_programs": len(config.suspend),
            "unload_ollama": config.unload_ollama, "min_available_ram_mib": config.min_available_ram_mib,
            "min_free_vram_mib": config.min_free_vram_mib, "ram_margin_mib": config.ram_margin_mib,
            "accept_paging": config.accept_paging}}
