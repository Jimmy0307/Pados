# SPDX-License-Identifier: AGPL-3.0-only
"""One small change through every step of ``pados factory``, on a throwaway repository.

Real: the commands of ``pados factory``, Git, the sandbox with its check, PostgreSQL, and the push. Not real, and named so in the
result:

- the worker: a fixed answer stands in for it. With ``--real-worker claude`` the installed ``claude`` does the task (one task, no
  tools). That is a call to a cloud model and uses its quota;
- the person: this script types the confirmations. That is a fixture of this synthetic test and approves nothing else;
- the review: the reviewer of Claude's work is Codex, and a run must not cost its quota. A fixed answer stands in for it
  unless ``--real-review`` is given;
- GitHub: a bare repository on this disk and a stand-in for ``gh``. No address outside this computer is pushed to.

  1. a project is registered as PUBLIC, a plan is approved, and the level is raised before the first call: nothing is
     sent, and the worker is not called;
  2. the level is lowered again and the run goes on: work, check, review, commit;
  3. the level is raised before the pull request: nothing is pushed. Lowered again, one branch and one draft exist.

It needs a database of its own whose name ends with ``_test`` (``PADOS_DB_*``), and removes the project it registered. With
``--pg-bin`` it starts a private PostgreSQL for that.
It signs in nowhere: when ``claude`` does not answer, the steps with an agent are NOT_LIVE_VALIDATED.

Evidence: ``<out>/FACTORY_E2E_RESULT.json``. Exit 0 when nothing FAILED, 3 when the agent could not be used.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from typer.testing import CliRunner, Result

sys.path.insert(0, str(Path(__file__).resolve().parent))
import identity_e2e as identity  # noqa: E402 - shared helpers
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers

from pados.config import get_settings  # noqa: E402
from pados.db.engine import session_scope  # noqa: E402
from pados.dev_factory import agents, cli, pull_request  # noqa: E402
from pados.dev_factory.plan import PLAN_SCHEMA  # noqa: E402
from pados.identity import person  # noqa: E402
from pados.memory.service import bootstrap_project  # noqa: E402

CONTRACT = "pados.factory-e2e.v1"
FAKE_GH = Path(__file__).resolve().parents[2] / "tests" / "dev_factory" / "fake_gh.py"
SOURCE = 'def total(prices):\n    """The sum of the prices."""\n    return 0\n'
TEST = ("import unittest\n\nfrom shop import total\n\n\nclass Total(unittest.TestCase):\n    def test_sum(self):\n"
        "        self.assertEqual(total([2, 3]), 5)\n        self.assertEqual(total([]), 0)\n")
URL = "https://github.com/acme/tool/pull/7"
UNUSABLE = ("AGENT_FAILED", "AGENT_TIMEOUT")
_RUN = CliRunner()


class Failed(Exception):
    pass


class Evidence:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []

    def step(self, name: str, passed: bool, **detail: Any) -> None:
        self.steps.append({"step": name, "status": "PASS" if passed else "FAIL", **detail})
        if not passed:
            raise Failed(name)

    def note(self, name: str, status: str, **detail: Any) -> None:
        self.steps.append({"step": name, "status": status, **detail})


def _git(root: Path, *argv: str) -> str:
    settings = ("-c", "user.name=synthetic", "-c", "user.email=synthetic@example.com", "-c", "core.autocrlf=false")
    return subprocess.run(["git", *settings, *argv], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _repository(folder: Path) -> Path:
    root = folder / "shop"
    root.mkdir()
    (root / "shop.py").write_text(SOURCE, encoding="utf-8", newline="\n")
    (root / "test_shop.py").write_text(TEST, encoding="utf-8", newline="\n")
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", "--all")
    _git(root, "commit", "--quiet", "-m", "synthetic shop")
    _git(root, "init", "--quiet", "--bare", str(folder / "remote.git"))
    _git(root, "push", "--quiet", str(folder / "remote.git"), "HEAD:refs/heads/trunk")
    _git(root, "remote", "add", "origin", "https://github.com/acme/tool.git")
    return root


def _stand_in_for_github(folder: Path) -> Path:
    programs = folder / "programs"
    programs.mkdir()
    shutil.copy(FAKE_GH, programs)
    if sys.platform == "win32":
        (programs / "gh.cmd").write_text(f'@"{sys.executable}" "%~dp0fake_gh.py" %*\n', encoding="utf-8")
    else:
        (programs / "gh").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/fake_gh.py" "$@"\n', encoding="utf-8")
        (programs / "gh").chmod(0o755)
    (programs / "gh.json").write_text(json.dumps({"repo view": {
        "id": "R_1", "nameWithOwner": "acme/tool", "visibility": "PRIVATE", "isArchived": False, "defaultBranchRef": {"name": "trunk"}},
        "pr list": [], "pr create": URL}), encoding="utf-8")
    return programs


def _plan(root: Path, folder: Path, python: str) -> Path:
    path = folder / "plan.json"
    path.write_text(json.dumps({
        "schema": PLAN_SCHEMA, "goal": "total() in shop.py returns the sum of the prices", "repository": str(root),
        "base": _git(root, "rev-parse", "HEAD"), "classification": "PUBLIC", "python": python, "max_repairs": 1, "max_agent_calls": 6,
        "agent_timeout_seconds": 240, "checks": [{"name": "tests", "argv": ["{python}", "-m", "unittest", "-q"], "timeout_seconds": 60}],
        "tasks": [{"task_id": "total", "objective": "Let total() in shop.py return the sum of the prices. Change nothing else.",
                   "paths": ["shop.py"], "checks": ["tests"], "risk": "LOW", "worker": "CLAUDE_CODE"}]}), encoding="utf-8")
    return path


def _stand_in(agent: Any) -> agents.AgentResult:
    answer = ({"verdict": "PASS", "findings": []} if agent == "CODEX"
              else {"edits": [{"path": "shop.py", "content": SOURCE.replace("return 0", "return sum(prices)")}]})
    return agents.AgentResult(True, json.dumps(answer))


def _agent(evidence: Evidence, real: frozenset[str]) -> Callable[..., agents.AgentResult]:
    """``real``: the agents that may be called. For every other one a fixed answer stands in."""
    installed = agents.call

    def call(agent: Any, prompt: str, *, timeout: int, **where: Any) -> agents.AgentResult:
        simulated = str(agent) not in real
        done = _stand_in(agent) if simulated else installed(agent, prompt, timeout=timeout, **where)
        evidence.calls.append({"agent": agent, "live": not simulated, "ok": done.ok, "failure": done.failure,
                               "characters_sent": len(prompt), "characters_answered": len(done.answer)})
        return done

    return call


def _typed(prompt: str) -> str:
    """The synthetic person: types the word that the prompt shows."""
    return prompt.removeprefix("Type ").split(" to ")[0].strip("'")


def _base_python() -> str:
    return str(getattr(sys, "_base_executable", sys.executable))


@contextmanager
def _surroundings(folder: Path, evidence: Evidence, real: frozenset[str]) -> Iterator[None]:
    programs = _stand_in_for_github(folder)
    environment = {"PADOS_HOME": str(folder / "home"), "PADOS_CONFIG_FILE": str(folder / "home" / "pados.env"), "PATH": os.pathsep.join([str(programs), os.environ["PATH"]])}
    with (patch.dict(os.environ, environment), patch.object(agents, "call", _agent(evidence, real)),
          patch.object(person, "_at_terminal", lambda: True), patch.object(person, "_typed", _typed),
          patch.object(person, "_account", lambda: "synthetic-e2e-script"),
          patch.object(pull_request, "_address", lambda _name: str(folder / "remote.git")), patch.object(pull_request, "PROTOCOL", "file")):
        yield


def _pados(*arguments: str) -> Result:
    return _RUN.invoke(cli.factory_app, list(arguments))


def _code(result: Result) -> str | None:
    found = re.search(r"REFUSED ([A-Z_]+)", result.output)
    if found:
        return found[1]
    broken = result.exception  # a command that broke off says so, too
    return None if broken is None or isinstance(broken, SystemExit) else f"BROKE_OFF_{type(broken).__name__}"


@contextmanager
def _project(root: Path) -> Iterator[Callable[[str], None]]:
    settings = get_settings()
    with session_scope(settings) as session:
        project = bootstrap_project(session, name=f"factory-e2e-{uuid4()}", root_path=root, classification="public")

    def level(value: str) -> None:
        with session_scope(settings) as session:
            session.execute(text("UPDATE projects SET classification = :level WHERE id = CAST(:id AS uuid)"), {"level": value, "id": project})

    try:
        yield level
    finally:
        with session_scope(settings) as session:
            session.execute(text("DELETE FROM projects WHERE id = CAST(:id AS uuid)"), {"id": project})


def _work(evidence: Evidence, folder: Path, root: Path, python: str, level: Callable[[str], None]) -> str | None:
    """The run's id when it is finished, None when the installed agent could not be used."""
    started = _pados("start", str(_plan(root, folder, python)))
    evidence.step("plan_approved", started.exit_code == 0, approval="SCRIPTED_SYNTHETIC", code=_code(started))
    run_id = str(re.findall(r'"run_id": "([0-9a-f-]+)"', started.stdout)[-1])
    level("confidential")
    held = _pados("run", run_id)
    evidence.step("raised_level_sends_nothing", _code(held) == "PROJECT_LEVEL_RAISED" and not evidence.calls, code=_code(held))
    level("public")
    done = _pados("run", run_id)
    live = [item for item in evidence.calls if item["live"]]
    worker = "LIVE" if any(item["agent"] == "CLAUDE_CODE" for item in live) else "SIMULATED"
    if live and all(item["failure"] in UNUSABLE for item in live):
        evidence.note("change_by_the_worker", "NOT_LIVE_VALIDATED", reason="the installed claude gave no answer", code=live[-1]["failure"])
        return None
    summary = json.loads(done.stdout) if done.exit_code == 0 else {}
    evidence.step("change_by_the_worker", summary.get("status") == "FINISHED_FOR_HUMAN_REVIEW", worker=worker, code=_code(done),
                  tasks=summary.get("tasks"), agent_calls=summary.get("agent_calls"),
                  check="LIVE_IN_SANDBOX", review="LIVE" if any(item["agent"] == "CODEX" for item in live) else "SIMULATED")
    diff = _git(root, "diff", "HEAD", str(summary["branch"]))
    evidence.step("only_the_allowed_file_changed", _git(root, "diff", "--name-only", "HEAD", str(summary["branch"])) == "shop.py", diff=diff[:2000])
    return run_id


def _publish(evidence: Evidence, folder: Path, run_id: str, level: Callable[[str], None]) -> None:
    def branches() -> list[str]:
        return _git(folder / "remote.git", "for-each-ref", "--format=%(refname)").splitlines()

    level("confidential")
    held = _pados("pr", run_id)
    evidence.step("raised_level_is_not_published", _code(held) == "PROJECT_LEVEL_RAISED" and branches() == ["refs/heads/trunk"], code=_code(held))
    level("public")
    sent = _pados("pr", run_id)
    asked = [json.loads(line)["arguments"] for line in (folder / "programs" / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    created = [item for item in asked if item[:2] == ["pr", "create"]]
    evidence.step("draft_pull_request", sent.exit_code == 0 and len(created) == 1 and "--draft" in created[0] and
                  branches() == [f"refs/heads/pados-factory/{run_id}/main", "refs/heads/trunk"],
                  github="SIMULATED", push="LIVE_TO_A_LOCAL_BARE_REPOSITORY", code=_code(sent))


def _run(evidence: Evidence, folder: Path, python: str, real: frozenset[str]) -> None:
    root = _repository(folder)
    with _surroundings(folder, evidence, real), _project(root) as level:
        run_id = _work(evidence, folder, root, python, level)
        if run_id is None:
            evidence.note("draft_pull_request", "NOT_LIVE_VALIDATED", reason="there is no finished run")
        else:
            _publish(evidence, folder, run_id, level)


@contextmanager
def _database(pg_bin: Path | None, evidence: Evidence, out: Path) -> Iterator[None]:
    """A private PostgreSQL for this run, or the one that the environment names."""
    if pg_bin is None:
        yield
        return
    with tempfile.TemporaryDirectory(prefix="pados-factory-pg-", ignore_cleanup_errors=True) as name:
        root, run = Path(name), dogfood.Run(out)
        evidence.steps += [{"step": item["step"], "status": item["status"], **item["detail"]} for item in run.steps]
        args = argparse.Namespace(pg_host="127.0.0.1", pg_port=identity.free_port(), pg_user="pados", api_port=identity.free_port())
        cluster = dogfood.Cluster(pg_bin, root, args.pg_port)
        dogfood.LANES.update(operational="pados_factory_test")
        try:
            cluster.start()
            env = dogfood.base_env(args, root, "")
            identity.migrate(args, run, env, "")
            with patch.dict(os.environ, env):
                get_settings.cache_clear()
                yield
        finally:
            get_settings.cache_clear()
            cluster.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description=str(__doc__).split("\n", 1)[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--python", default=_base_python(), help="the interpreter for the check")
    parser.add_argument("--real-review", action="store_true", help="let the installed Codex review; it uses its quota")
    parser.add_argument("--real-worker", choices=("claude",), help="let the installed Claude Code do the task: a call to a cloud model")
    parser.add_argument("--pg-bin", type=Path, help="PostgreSQL bin dir: start a private loopback cluster")
    arguments = parser.parse_args()
    if arguments.pg_bin is None and not get_settings().db_name.endswith("_test"):
        parser.error("PADOS_DB_NAME must name a database of its own that ends with _test")
    real = frozenset([*(["CLAUDE_CODE"] if arguments.real_worker else []), *(["CODEX"] if arguments.real_review else [])])
    arguments.out.mkdir(parents=True, exist_ok=True)
    evidence, begun = Evidence(), datetime.now(UTC)
    with _database(arguments.pg_bin, evidence, arguments.out.resolve()), \
            tempfile.TemporaryDirectory(prefix="pados-factory-e2e-", ignore_cleanup_errors=True) as name, contextlib.suppress(Failed):
        _run(evidence, Path(name).resolve(), arguments.python, real)
    statuses = [item["status"] for item in evidence.steps]
    verdict = "FAIL" if "FAIL" in statuses else "NOT_LIVE_VALIDATED" if "NOT_LIVE_VALIDATED" in statuses else "PASS"
    result = {"contract": CONTRACT, "result": verdict, "started": begun.isoformat(), "finished": datetime.now(UTC).isoformat(),
              "platform": sys.platform, "worker": arguments.real_worker or "STAND_IN",
              "steps": evidence.steps, "agent_calls": evidence.calls}
    text_out = json.dumps(result, indent=2, sort_keys=True) + "\n"
    (arguments.out / "FACTORY_E2E_RESULT.json").write_text(text_out, encoding="utf-8")
    sys.stdout.write(text_out)
    return {"PASS": 0, "FAIL": 1}.get(verdict, 3)


if __name__ == "__main__":
    raise SystemExit(main())
