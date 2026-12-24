# SPDX-License-Identifier: AGPL-3.0-only
"""Factory runs, read only. A factory run leaves operational files, not PADOS state.

Approving a plan and answering a Decision Request need a person who types a confirmation at a real terminal
(``dev_factory.cli``), so the page shows the exact command and never sends an answer. Nothing here takes the run's
lock: whether a process works on a run at this moment is not known, only when it last wrote something. What a person can
do from the page (go on, stop, discard) is in ``pados.factory_desk``.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.connectivity.storage import read_json
from pados.dev_factory import control
from pados.dev_factory.journal import DONE, ISSUE, Journal
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.shown import escaped, hide_keys
from pados.install.home import HomeError, resolve_home
from pados.training._chain import ChainedLogError
from pados.work_management.common import WorkRefused

RUNS_MAX = 50
EVENTS_MAX = 100
# What the runner writes; anything else must not become part of a command a person copies to a terminal.
_DECISION_ID = re.compile(r"[0-9A-Za-z_-]{1,64}")
_OPTION = re.compile(r"[A-Z_]{1,40}")
_RUN_ID = re.compile(r"^[0-9]{8}-[0-9a-f]{8}$")


def factory_root(environ: Mapping[str, str] | None = None) -> Path | None:
    try:
        return Path(resolve_home(environ if environ is not None else os.environ)) / "factory"
    except HomeError:
        return None


def _shown(value: object, limit: int = 1000) -> str:
    """An agent can write this text: what cannot be seen is shown as its escape, and no credential-shaped text."""
    text = hide_keys(str(value or ""))
    return escaped(text if len(text) <= limit else f"{text[:limit]} …", keep="\n\t")


def _decision(run_id: str, item: dict[str, Any]) -> dict[str, Any]:
    decision_id = str(item["decision_id"])
    options = [str(option) for option in item["options"]]
    if not _DECISION_ID.fullmatch(decision_id) or not all(_OPTION.fullmatch(option) for option in options):
        raise ValueError("RUN_STATE_UNREADABLE")
    return {"decision_id": decision_id, "task_id": _shown(item["task_id"], 80), "kind": _shown(item["kind"], 80),
            "question": _shown(item["question"]), "options": options, "branch": _shown(item.get("branch"), 200) or None,
            "commands": [f"pados factory decide {run_id} {decision_id} {option}" for option in options]}


def _tasks(state: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    objectives = {str(task.get("task_id")): task.get("objective") for task in plan.get("tasks", [])}
    return [{"task_id": _shown(name, 80), "objective": _shown(objectives.get(name), 500), "status": str(item["status"]),
             "attempts": int(item["attempts"]), "problem": _shown(item.get("problem")) or None}
            for name, item in state["tasks"].items()]


def _read(directory: Path) -> dict[str, Any]:
    state = Journal(directory).state()
    document = read_json(directory / "plan.json")
    plan = document if isinstance(document, dict) else {}
    tasks, run_id = _tasks(state, plan), directory.name
    wish = control.read(directory)
    discarded = wish.wanted == control.DISCARDED  # then nobody is asked anything any more
    pending = [] if discarded else [_decision(run_id, item) for item in state["decisions"] if item["answer"] is None]
    finished = all(task["status"] == DONE for task in tasks)
    status = ("DISCARDED" if discarded else "FINISHED_FOR_HUMAN_REVIEW" if finished else "WAITING_FOR_DECISION" if pending
              else "STOPPED_OR_WORKING")
    # Only the folder's name: the full path would show the person's home directory.
    repository = re.split(r"[\\/]", str(plan.get("repository") or "").rstrip("\\/"))[-1]
    return {"kind": "FACTORY", "id": run_id, "status": status, "goal": _shown(plan.get("goal"), 500),
            "started_from": ISSUE if state.get("started_from") == ISSUE else None,  # a run from before 2026-12-24 has no such field
            "repository": _shown(repository, 120), "classification": _shown(plan.get("classification"), 40),
            "branch": _shown(state["branch"], 200) or None, "agent_calls": int(state["agent_calls"]), "tasks": tasks,
            "tasks_done": sum(task["status"] == DONE for task in tasks), "decisions": pending,
            "last_activity_at": datetime.fromtimestamp((directory / "state.json").stat().st_mtime, UTC),
            "wanted": wish.wanted, "refusal": wish.code,
            "command": None if finished or pending or discarded else f"pados factory run {run_id}"}


def list_factory_runs(root: Path | None) -> dict[str, Any]:
    """Newest first. A run that can not be read is listed with its code, never hidden."""
    try:
        names = sorted((item.name for item in root.iterdir() if _RUN_ID.fullmatch(item.name)), reverse=True) if root else []
    except OSError:
        names = []
    runs: list[dict[str, Any]] = []
    for name in names[:RUNS_MAX]:
        try:
            runs.append(_read(Path(str(root)) / name))
        except (FactoryError, KeyError, TypeError, ValueError, OSError, AttributeError):
            runs.append({"kind": "FACTORY", "id": name, "status": "UNREADABLE", "code": "RUN_STATE_UNREADABLE",
                         "tasks": [], "decisions": []})
    return {"runs": runs, "truncated": len(names) > RUNS_MAX}


def factory_run(root: Path | None, run_id: str) -> dict[str, Any]:
    if root is None or not _RUN_ID.fullmatch(run_id) or not (root / run_id).is_dir():
        raise WorkRefused("RUN_NOT_FOUND", 404)
    directory = root / run_id
    try:
        run = _read(directory)
    except (FactoryError, KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
        raise WorkRefused("RUN_STATE_UNREADABLE") from exc
    try:
        events, log = Journal(directory).events(), "VERIFIED"
    except ChainedLogError:
        events, log = [], "FACTORY_LOG_CORRUPT"
    folder = directory / "evidence"
    return {**run, "log": log, "events": [
        {"at": item["at"], "event": _shown(item["event"], 80), "task_id": _shown(item["task_id"], 80),
         "detail": _shown(item["detail"], 400)} for item in reversed(events[-EVENTS_MAX:])],
        "evidence": sorted(_shown(item.name, 160) for item in folder.glob("*.json"))[-200:] if folder.is_dir() else []}
