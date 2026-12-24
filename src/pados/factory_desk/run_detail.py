# SPDX-License-Identifier: AGPL-3.0-only
"""One factory run in full: tasks, checks, reviews, the change as text, receipts, and what a person can do next.

PROJECTION ONLY. Everything an agent wrote is shown with its invisible characters as escapes, and a text shaped like a
credential is withheld as a whole. A repository is named by its folder; its place on the disk is not told.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pados.connectivity.storage import read_json
from pados.dev_factory import control
from pados.dev_factory.journal import DONE, ISSUE, PENDING, REJECTED, WORKING, Journal
from pados.dev_factory.plan import FactoryError, Plan, high_risk, reviewer_of
from pados.dev_factory.pull_request import created
from pados.dev_factory.runner import OPTIONS
from pados.dev_factory.tree import Repository, secret_shaped
from pados.work_management.common import WorkRefused
from pados.work_management.factory_view import _RUN_ID, _shown, factory_run

DIFF_MAX = 200_000
EVIDENCE_MAX = 200
OUTPUT_MAX, PROBLEM_MAX, TEXT_MAX = 6_000, 4_000, 8_000
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_EVIDENCE = re.compile(r"(?P<task>[a-z0-9][a-z0-9-]{0,39})-(?P<attempt>[0-9]{1,6}|accepted)-(?:check-(?P<check>[0-9]{1,3})|review)\.json")
_BRANCH = re.compile(r"pados-factory/[0-9]{8}-[0-9a-f]{8}/[a-z0-9][a-z0-9-]{0,39}")


def _directory(root: Path | None, run_id: str) -> Path:
    if root is None or not _RUN_ID.fullmatch(run_id) or not (root / run_id).is_dir():
        raise WorkRefused("RUN_NOT_FOUND", 404)
    return root / run_id


def _check(document: Mapping[str, Any]) -> dict[str, Any]:
    code = document.get("exit_code")
    return {"kind": "CHECK", "name": _shown(document.get("check"), 80), "exit_code": code,
            "passed": code == 0 and document.get("sources_unchanged") is True,
            "sources_unchanged": document.get("sources_unchanged") is True, "stopped": _shown(document.get("stopped"), 40) or None,
            "output": _shown(str(document.get("output") or "")[-OUTPUT_MAX:], OUTPUT_MAX)}


def _review(document: Mapping[str, Any]) -> dict[str, Any]:
    raw = document.get("review")
    review: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    return {"kind": "REVIEW", "name": _shown(document.get("reviewer"), 40), "verdict": _shown(review.get("verdict"), 40) or None,
            "passed": review.get("verdict") == "PASS", "failure": _shown(document.get("failure"), 80) or None,
            "findings": [{key: _shown(item.get(key), PROBLEM_MAX if key == "problem" else 400) for key in ("severity", "file", "problem")}
                         for item in review.get("findings") or [] if isinstance(item, dict)][:50]}


def _receipts(directory: Path) -> list[dict[str, Any]]:
    """The evidence files, newest last, each with the digest of the file and the tree it speaks of."""
    folder = directory / "evidence"
    files = sorted(folder.glob("*.json"), key=lambda item: item.stat().st_mtime) if folder.is_dir() else []
    found = []
    for path in files[-EVIDENCE_MAX:]:
        named, document = _EVIDENCE.fullmatch(path.name), read_json(path)
        if named is None or not isinstance(document, dict):
            continue
        shown = _check(document) if named["check"] else _review(document)
        found.append({**shown, "file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                      "task_id": named["task"], "attempt": named["attempt"], "tree": _shown(document.get("tree"), 64),
                      "export_sha256": _shown(document.get("export_sha256"), 64)})
    return found


def _tasks(plan: Plan, state: Mapping[str, Any]) -> list[dict[str, Any]]:
    found = []
    for task in plan.tasks:
        item = state["tasks"][task.task_id]
        found.append({"task_id": task.task_id, "objective": _shown(task.objective, TEXT_MAX), "status": str(item["status"]),
                      "attempts": int(item["attempts"]), "problem": _shown(item.get("problem"), PROBLEM_MAX) or None,
                      "worker": task.worker, "reviewer": reviewer_of(task), "risk": task.risk.value, "asks_person": high_risk(task),
                      "depends_on": list(task.depends_on), "paths": [_shown(path, 400) for path in task.paths],
                      "checks": [_shown(name, 80) for name in task.checks], "commit": _shown(item.get("commit"), 64) or None})
    return found


def _runnable(plan: Plan, state: Mapping[str, Any]) -> bool:
    tasks = state["tasks"]
    return any(tasks[task.task_id]["status"] in (PENDING, WORKING) and all(tasks[item]["status"] == DONE for item in task.depends_on)
               for task in plan.tasks)


def blocked_code(plan: Plan, state: Mapping[str, Any]) -> str | None:
    """Why a start would do nothing, or None."""
    if all(item["status"] == DONE for item in state["tasks"].values()):
        return "RUN_IS_FINISHED"
    if int(state["agent_calls"]) >= plan.max_agent_calls:
        return "AGENT_BUDGET_SPENT"
    if not _runnable(plan, state):
        rejected = any(item["status"] == REJECTED for item in state["tasks"].values())
        waits = any(item["answer"] is None for item in state["decisions"])
        return "RUN_WAITS_FOR_DECISION" if waits else "TASK_WAS_REJECTED" if rejected else "RUN_HAS_NOTHING_TO_DO"
    return None


def _next(run_id: str, state: Mapping[str, Any], wish: control.Control, blocked: str | None, base: str) -> dict[str, Any]:
    """What a person can do now. ``commands`` belong to a terminal; ``actions`` have a button."""
    branches = [name for name in {str(state["branch"] or ""), *(str(item.get("branch") or "") for item in state["decisions"])}
                if _BRANCH.fullmatch(name)]
    if wish.wanted == control.DISCARDED:
        return {"code": "DISCARDED", "actions": [], "commands": [f"git branch -D {' '.join(sorted(branches))}"] if branches else []}
    if blocked == "RUN_IS_FINISHED":
        main = f"pados-factory/{run_id}/main"
        return {"code": "REVIEW_BRANCH", "actions": ["discard"],
                "commands": [f"git log -p {base}..{main}", f"pados factory pr {run_id}"] if _COMMIT.fullmatch(base) else []}
    if wish.wanted == control.RUN:
        return {"code": "WORKING", "actions": ["stop", "discard"], "commands": []}
    if blocked is None:
        return {"code": "START", "actions": ["start", "stop", "discard"], "commands": [f"pados factory run {run_id}"]}
    code = "DECIDE" if blocked == "RUN_WAITS_FOR_DECISION" else "NEW_PLAN"
    return {"code": code, "reason": blocked, "actions": ["discard"], "commands": []}


def run_detail(root: Path | None, run_id: str, *, drive: str | None = None) -> dict[str, Any]:
    """The list's view of the run with everything the page of one run needs."""
    directory = _directory(root, run_id)
    view = factory_run(root, run_id)
    try:
        journal = Journal(directory)
        state, plan, wish = journal.state(), journal.plan(), control.read(directory)
        blocked = blocked_code(plan, state)
        origin = ISSUE if state.get("started_from") == ISSUE else None  # a run from before 2026-12-24 has no such field
        return {**view, "started_from": origin, "goal": _shown(plan.goal, TEXT_MAX), "tasks": _tasks(plan, state), "receipts": _receipts(directory),
                "skills": [{"name": _shown(item.name, 64), "sha256": item.sha256} for item in plan.skills], "plan_digest": plan.digest, "base": plan.base, "checkpoint": _shown(state["checkpoint"], 64),
                "commands": {check.name: [_shown(part, 400) for part in check.argv] for check in plan.checks},
                "limits": {"max_agent_calls": plan.max_agent_calls, "max_attempts_per_task": plan.max_repairs + 1},
                "wanted": wish.wanted, "refusal": wish.code, "drive": drive,
                "pull_request": created(directory), "next": _next(run_id, state, wish, blocked, plan.base)}
    except FactoryError as exc:
        raise WorkRefused(exc.code) from None
    except (KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
        raise WorkRefused("RUN_STATE_UNREADABLE") from exc


def _commits(journal: Journal, plan: Plan, of: str | None) -> tuple[str, str]:
    """(from, to). Without ``of`` the whole branch; with it, the candidate that one Decision Request is about."""
    state = journal.state()
    if of is None:
        return plan.base, str(state["checkpoint"])
    request = next((item for item in state["decisions"] if item["decision_id"] == of), None)
    if request is None or request["kind"] not in OPTIONS or not request.get("commit"):
        raise WorkRefused("CHANGE_NOT_FOUND", 404)
    return f"{request['commit']}^", str(request["commit"])


def run_diff(root: Path | None, run_id: str, of: str | None = None) -> dict[str, Any]:
    """The change as text, read from Git objects only. Nothing is checked out and nothing in the repository changes.

    A change with text shaped like a real key is withheld as a whole; a line that only looks like one is hidden alone."""
    directory = _directory(root, run_id)
    try:
        journal = Journal(directory)
        plan = journal.plan()
        start, end = _commits(journal, plan, of)
        if not all(_COMMIT.fullmatch(item.removesuffix("^")) for item in (start, end)):
            raise WorkRefused("RUN_STATE_UNREADABLE")
        repository = Repository.open(Path(plan.repository), run_id, directory)
        base, tree = repository.tree_of(start), repository.tree_of(end)
        files, diff = repository.changed(base, tree), repository.diff(base, tree)
    except FactoryError as exc:
        raise WorkRefused(exc.code) from None
    except (KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
        raise WorkRefused("RUN_STATE_UNREADABLE") from exc
    held = secret_shaped([diff.encode("utf-8", "replace")])
    return {"files": [_shown(path, 400) for path in files], "commit": end, "tree": tree, "characters": len(diff),
            "truncated": len(diff) > DIFF_MAX, "withheld": "DIFF_HOLDS_A_KEY" if held else None,
            "sha256": hashlib.sha256(diff.encode("utf-8", "replace")).hexdigest(),
            "text": "" if held else "\n".join(_shown(line, DIFF_MAX) for line in diff[:DIFF_MAX].split("\n"))}
