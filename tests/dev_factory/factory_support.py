# SPDX-License-Identifier: AGPL-3.0-only
"""A scripted agent and a check runner without a boundary, for tests of the run logic only."""
from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.dev_factory.agents import AgentResult
from pados.dev_factory.plan import PLAN_SCHEMA, Plan, parse_plan
from pados.dev_factory.runner import Factory
from pados.dev_factory.sandbox import Limits, SandboxResult, Toolchain

PASS = {"verdict": "PASS", "findings": []}
CHANGES = {"verdict": "CHANGES_REQUIRED", "findings": [{"severity": "BLOCKING", "file": "a.py", "problem": "returns the wrong value"}]}


def git(root: Path, *argv: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *argv], cwd=root,
                          check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def make_repository(root: Path) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "--quiet", "--initial-branch=main")
    (root / "a.py").write_bytes(b"A = 0\n")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "base")
    return root


def edit(path: str, content: str | None) -> dict[str, Any]:
    return {"edits": [{"path": path, "delete": True} if content is None else {"path": path, "content": content}]}


def task(task_id: str, path: str, **change: Any) -> dict[str, Any]:
    return {"task_id": task_id, "objective": f"Set the value in {path}", "paths": [path], "checks": ["compiles"], **change}


def plan(root: Path, *tasks: dict[str, Any], **change: Any) -> Plan:
    return parse_plan({"schema": PLAN_SCHEMA, "goal": "g", "repository": str(root), "base": git(root, "rev-parse", "HEAD"),
                       "classification": "PUBLIC", "python": sys.executable, "tasks": list(tasks), "max_repairs": 0,
                       "checks": [{"name": "compiles", "argv": ["{python}", "-m", "compileall", "-q", "."]}], **change})


class Agents:
    """Workers give the next scripted answer; reviewers the next review, PASS when there is none left."""

    def __init__(self, work: Sequence[Any], reviews: Sequence[Any] = ()) -> None:
        self.work, self.reviews, self.calls = list(work), list(reviews), list[tuple[str, dict[str, Any]]]()

    def __call__(self, agent: str, prompt: str, *, timeout: int) -> AgentResult:
        asked = json.loads(prompt)
        self.calls.append((agent, asked))
        if "complete_diff" in asked:
            answer = self.reviews.pop(0) if self.reviews else PASS
        else:
            answer = self.work.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return AgentResult(True, answer if isinstance(answer, str) else json.dumps(answer))

    def prompts(self, key: str) -> list[Any]:
        return [asked[key] for _, asked in self.calls if key in asked]


class NoBoundary:
    toolchain = Toolchain(sys.executable, (), sys.executable)

    def __enter__(self) -> NoBoundary:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def prepare_tree(self, tree: Path) -> None:
        tree.mkdir(parents=True)

    def verify(self, secrets: Sequence[Path]) -> None:
        assert secrets

    def run(self, argv: Sequence[str], tree: Path, *, limits: Limits, timeout: float) -> SandboxResult:
        done = subprocess.run(list(argv), cwd=tree, capture_output=True, timeout=timeout, check=False)
        return SandboxResult(done.returncode, done.stdout + done.stderr)


def factory(tmp_path: Path, approved: Plan, agents: Agents, **options: Any) -> Factory:
    options.setdefault("sandbox", lambda _plan, _work: NoBoundary())
    made = Factory(tmp_path / "home" / "factory" / "r1", Settings(_env_file=None), agent=agents, **options)
    made.start(approved, approved_digest=approved.digest, approved_by="test")
    return made
