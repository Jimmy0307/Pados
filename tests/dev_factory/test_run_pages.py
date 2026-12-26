# SPDX-License-Identifier: AGPL-3.0-only
"""What the factory pages show of a real run (scripted agents, real Git), and what a browser can and can not do."""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from factory_support import CHANGES, Agents, NoBoundary, edit, git, make_repository, plan, task
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from pados.config import Settings
from pados.dev_factory import cli, control
from pados.dev_factory.plan import Plan
from pados.dev_factory.runner import Factory
from pados.dev_factory.tree import secret_shaped
from pados.factory_desk import plans, routes
from pados.factory_desk.run_detail import run_detail, run_diff
from pados.identity.scopes import SESSION_ALLOWED
from pados.local_question.service import Answer, QuestionFailed
from pados.work_management import factory_view
from pados.work_management.common import WorkRefused

RUN = "20261224-0a1b2c3d"
PROJECT = "11111111-1111-4111-8111-111111111111"
UNSEEN = "\u202eabc\u202c x\u200by \ufe01\u3164\U000e0041"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path / "repo")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    made = tmp_path / "home" / "factory"
    monkeypatch.setattr(factory_view, "factory_root", lambda: made)
    return made


def run(root: Path, approved: Plan, agents: Agents, advance: bool = True) -> Factory:
    made = Factory(root / RUN, Settings(_env_file=None), agent=agents, sandbox=lambda _plan, _work: NoBoundary())
    made.start(approved, approved_digest=approved.digest, approved_by="someone")
    if advance:
        made.advance()
    return made


def test_the_page_has_checks_reviews_receipts_and_the_change(root: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = 1\n"), edit("a.py", "A = 2\n")], [CHANGES])
    run(root, plan(repository, task("one", "a.py"), max_repairs=1), agents)
    page = run_detail(root, RUN)
    [shown] = page["tasks"]
    assert (shown["worker"], shown["reviewer"], shown["risk"], shown["attempts"], shown["status"]) == (
        "CODEX", "CLAUDE_CODE", "MEDIUM", 2, "DONE")
    assert [(item["kind"], item["attempt"], item["passed"]) for item in page["receipts"]] == [
        ("CHECK", "1", True), ("REVIEW", "1", False), ("CHECK", "2", True), ("REVIEW", "2", True)]
    assert page["receipts"][1]["findings"][0]["problem"] == "returns the wrong value"
    assert all(len(item["sha256"]) == 64 and len(item["export_sha256"]) == 64 for item in page["receipts"])
    assert page["next"]["code"] == "REVIEW_BRANCH" and f"pados factory pr {RUN}" in page["next"]["commands"]
    diff = run_diff(root, RUN)
    assert diff["files"] == ["a.py"] and "+A = 2" in diff["text"] and not diff["truncated"] and diff["withheld"] is None
    assert str(repository) not in json.dumps([page, diff], default=str) and "someone" not in json.dumps(page, default=str)


def test_a_waiting_candidate_has_its_own_change_and_its_commands(root: Path, repository: Path) -> None:
    run(root, plan(repository, task("risky", "a.py", risk="HIGH")), Agents([edit("a.py", "A = 1\n")]))
    page = run_detail(root, RUN)
    assert (page["next"]["code"], page["next"]["actions"]) == ("DECIDE", ["discard"])
    [request] = page["decisions"]
    assert "+A = 1" in run_diff(root, RUN, request["decision_id"])["text"] and run_diff(root, RUN)["text"] == ""
    with pytest.raises(WorkRefused, match="CHANGE_NOT_FOUND"):
        run_diff(root, RUN, "somebody")


def test_invisible_text_is_shown_and_reaches_the_worker_unchanged(root: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", f"A = 1  # {UNSEEN}\n")])
    objective = f"Set the value {UNSEEN}"
    run(root, plan(repository, task("one", "a.py", objective=objective), goal=UNSEEN), agents)
    shown = json.dumps([run_detail(root, RUN), run_diff(root, RUN), factory_view.list_factory_runs(root)], default=str, ensure_ascii=False)
    assert not set(UNSEEN) & set(shown) - set("abcxy ")
    assert "\\u202e" in run_detail(root, RUN)["tasks"][0]["objective"] and "\\udb40\\udc41" in run_diff(root, RUN)["text"]
    assert agents.prompts("task") == [objective]


def test_a_change_that_holds_a_key_is_withheld(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pados.dev_factory.runner.refuse_held_keys", lambda _before, _changed: None)  # a run of an earlier version
    key = "AKIA" + "ABCDEFGHIJKLMNOP"
    (repository / "a.py").write_bytes(f"A = '{key}'\n".encode())  # already in the repository; the change removes it
    git(repository, "commit", "--quiet", "-am", "old")
    run(root, plan(repository, task("one", "a.py")), Agents([edit("a.py", "A = 1\n")]))
    diff = run_diff(root, RUN)
    assert diff["withheld"] == "DIFF_HOLDS_A_KEY" and key not in json.dumps(diff) and diff["files"] == ["a.py"]


def test_a_long_change_is_cut_and_says_so(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run(root, plan(repository, task("one", "a.py")), Agents([edit("a.py", "A = 1\n" * 50)]))
    monkeypatch.setattr("pados.factory_desk.run_detail.DIFF_MAX", 100)
    diff = run_diff(root, RUN)
    assert diff["truncated"] and len(diff["text"]) <= 100 and diff["characters"] > 100


def test_a_plan_changed_after_the_approval_is_refused(root: Path, repository: Path) -> None:
    made = run(root, plan(repository, task("one", "a.py")), Agents([]), advance=False)
    saved = made.journal.directory / "plan.json"
    saved.write_text(saved.read_text(encoding="utf-8").replace('"g"', '"other"'), encoding="utf-8")
    for refused in (lambda: run_detail(root, RUN), lambda: run_diff(root, RUN)):
        with pytest.raises(WorkRefused, match="PLAN_CHANGED_AFTER_APPROVAL"):
            refused()


def test_a_repository_that_is_gone_is_a_plain_refusal(root: Path, repository: Path, tmp_path: Path) -> None:
    run(root, plan(repository, task("one", "a.py")), Agents([]), advance=False)
    repository.rename(tmp_path / "moved")
    with pytest.raises(WorkRefused, match="GIT_UNAVAILABLE"):
        run_diff(root, RUN)


KEYS = ["AIza" + "A1b2C" * 7, "sk_" + "live_" + "A1b2" * 7, "ghp_" + "A1b2" * 9]


@pytest.mark.parametrize("key", KEYS)
def test_a_key_in_any_text_of_a_run_is_hidden(root: Path, repository: Path, key: str) -> None:
    """Whatever the scanner of a push knows, the page and the terminal hide too."""
    assert secret_shaped([key.encode()])
    finding = {**CHANGES, "findings": [{**CHANGES["findings"][0], "problem": f"remove {key} here"}]}  # type: ignore[index]
    run(root, plan(repository, task("one", "a.py", objective=f"Set {key}"), goal=f"Use {key}"), Agents([edit("a.py", "A = 1\n")], [finding]))
    assert key not in json.dumps([run_detail(root, RUN), factory_view.list_factory_runs(root)], default=str)
    assert key not in json.dumps(cli.readable(Factory(root / RUN, Settings(_env_file=None)).summary()))


# --- the routes -------------------------------------------------------------------------------------------------------
class Projects:
    """The one query the plan desk makes."""

    def __init__(self, folder: Path, level: str = "public", status: str = "active") -> None:
        self.row = {"id": PROJECT, "root_path": str(folder), "classification": level, "status": status}

    away = False

    def execute(self, _sql: Any, _values: Any) -> Projects:
        if self.away:
            raise OperationalError("SELECT", {}, Exception("the server closed the connection"))
        return self

    def mappings(self) -> Projects:
        return self

    def all(self) -> list[dict[str, Any]]:
        return [self.row]


def client(projects: Projects, monkeypatch: pytest.MonkeyPatch, state: str = "WORKING") -> TestClient:
    @contextmanager
    def scope(_settings: Any) -> Iterator[Any]:
        yield projects

    monkeypatch.setattr(routes.FactorySupervisor, "state", lambda _self: state)
    app = FastAPI()
    routes.register_factory_routes(app, Settings(_env_file=None), control_auth=Depends(lambda: None), session_scope=scope)
    return TestClient(app)


def test_start_stop_and_discard_write_one_wish(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = run(root, plan(repository, task("one", "a.py")), Agents([]), advance=False)
    web, here = client(Projects(repository), monkeypatch), f"/control/factory-runs/{RUN}"
    assert web.get(here).json()["run"]["next"]["code"] == "START"
    for _ in range(2):
        assert web.post(f"{here}/start").json()["run"]["next"]["code"] == "WORKING"
    assert control.read(made.journal.directory).revision == 1
    assert web.post(f"{here}/stop").json()["run"]["wanted"] == "STOP"
    assert web.post(f"{here}/discard").json()["run"]["status"] == "DISCARDED"
    assert web.post(f"{here}/start").json()["detail"] == "RUN_DISCARDED"
    assert web.post(f"{here}/stop").json()["detail"] == "RUN_DISCARDED"
    assert [item["event"] for item in made.journal.events()] == ["RUN_CREATED", "START_REQUESTED", "STOP_REQUESTED", "RUN_DISCARDED"]


@pytest.mark.parametrize(("change", "code"), [({}, "RUN_WAITS_FOR_DECISION"), ({"max_agent_calls": 1}, "AGENT_BUDGET_SPENT")])
def test_a_run_that_cannot_go_on_is_not_started(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any],
                                               code: str) -> None:
    run(root, plan(repository, task("one", "a.py", risk="HIGH"), **change), Agents([edit("a.py", "A = 1\n")]))
    refused = client(Projects(repository), monkeypatch).post(f"/control/factory-runs/{RUN}/start")
    assert (refused.status_code, refused.json()["detail"]) == (409, code)


def test_without_a_supervisor_a_start_says_so_and_wishes_nothing(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = run(root, plan(repository, task("one", "a.py")), Agents([]), advance=False)
    refused = client(Projects(repository), monkeypatch, "OFF").post(f"/control/factory-runs/{RUN}/start")
    assert refused.json()["detail"] == "FACTORY_SUPERVISOR_OFF" and control.read(made.journal.directory).wanted == control.NONE


def test_a_project_whose_level_was_raised_does_not_go_to_the_cloud(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = run(root, plan(repository, task("one", "a.py")), Agents([]), advance=False)
    projects = Projects(repository)
    web = client(projects, monkeypatch)
    draft = web.post(f"/control/projects/{PROJECT}/factory-drafts", json={"goal": "Change it", "use_model": False}).json()["draft"]
    projects.row["classification"] = "confidential"
    for path, body in ((f"factory-runs/{RUN}/start", {}), (f"factory-drafts/{draft['id']}/submit", {"revision": draft["revision"]})):
        refused = web.post(f"/control/{path}", json=body)
        assert (refused.status_code, refused.json()["detail"]) == (409, "PROJECT_LEVEL_RAISED")
    projects.row.update(classification="public", status="archived")
    assert web.post(f"/control/factory-runs/{RUN}/start").json()["detail"] == "PROJECT_IS_ARCHIVED"
    projects.away = True
    assert web.post(f"/control/factory-runs/{RUN}/start").json()["detail"] == "PROJECT_LEVEL_UNREADABLE"
    assert control.read(made.journal.directory).wanted == control.NONE


def test_no_route_approves_decides_or_publishes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = client(Projects(tmp_path), monkeypatch).app
    assert isinstance(app, FastAPI)
    paths = {path for path in app.openapi()["paths"] if "factory" in path}
    assert not [path for path in paths if any(word in path for word in ("approve", "decide", "accept", "{run_id}/pr", "pull"))]
    assert {("POST", path) for path in paths if "post" in app.openapi()["paths"][path]} <= SESSION_ALLOWED


def _proposal(*tasks: dict[str, Any]) -> Any:
    def ask(*_: Any, prompt: Any, **asked: Any) -> Answer:
        assert "a.py" in prompt(5000) and asked["project_id"] == PROJECT
        return Answer({}, "small-model", json.dumps({"tasks": list(tasks)}))

    return ask


ONE = {"task_id": "one", "objective": "Set the value", "depends_on": [], "paths": ["a.py"], "risk": "LOW"}


def test_words_become_a_draft_that_a_person_edits_and_asks_for(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plans, "ask", _proposal(ONE))
    web = client(Projects(repository), monkeypatch)
    made = web.post(f"/control/projects/{PROJECT}/factory-drafts", json={"goal": "Set it"}).json()["draft"]
    assert (made["written_by"], made["model"], made["status"], made["command"]) == ("MODEL", "small-model", "DRAFT", None)
    assert made["plan"]["repository"] == "repo" and str(repository) not in json.dumps(made)
    here, shown = f"/control/factory-drafts/{made['id']}", made["plan"]
    tasks = [{key: value for key, value in item.items() if key != "reviewer"} for item in shown["tasks"]]
    body = {"revision": 1, "goal": "Set it well", "tasks": tasks, "checks": shown["checks"], "max_repairs": 1, "max_agent_calls": 9}
    assert web.post(f"{here}/edit", json=body).json()["draft"]["revision"] == 2
    assert web.post(f"{here}/edit", json=body).json()["detail"] == "DRAFT_CHANGED_SINCE_READ"
    assert web.post(f"{here}/edit", json={**body, "python": "C:/evil.exe"}).status_code == 422
    asked = web.post(f"{here}/submit", json={"revision": 2}).json()["draft"]
    assert (asked["status"], asked["command"]) == ("WAITING_FOR_APPROVAL", f"pados factory approve {made['id']}")
    assert not root.exists()  # nothing became a run
    assert web.get("/control/factory-drafts").json()["drafts"][0]["id"] == made["id"]
    assert web.post(f"{here}/delete", json={"revision": 3}).json()["deleted"] and web.get(here).status_code == 404


@pytest.mark.parametrize("tasks", [[], [{**ONE, "paths": ["../x"]}], [ONE, ONE], [{**ONE, "depends_on": ["two"]}], [{**ONE, "objective": "a\u202eb"}]])
def test_a_bad_answer_of_the_model_is_said_and_stores_nothing(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch, tasks: Any) -> None:
    monkeypatch.setattr(plans, "ask", _proposal(*tasks))
    web = client(Projects(repository), monkeypatch)
    refused = web.post(f"/control/projects/{PROJECT}/factory-drafts", json={"goal": "Set it"})
    assert refused.status_code == 409 and refused.json()["detail"] == "LOCAL_MODEL_ANSWER_UNUSABLE"
    assert web.get("/control/factory-drafts").json()["drafts"] == []


def test_without_a_model_a_person_can_write_the_plan(root: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any, **__: Any) -> Answer:
        raise QuestionFailed("LOCAL_MODEL_NOT_READY", "PROVIDER_NOT_CONFIGURED")

    monkeypatch.setattr(plans, "ask", refuse)
    web = client(Projects(repository, "internal"), monkeypatch)
    asked = {"goal": "Set it", "use_model": True}
    assert web.post(f"/control/projects/{PROJECT}/factory-drafts", json=asked).json()["detail"] == "LOCAL_MODEL_NOT_READY: PROVIDER_NOT_CONFIGURED"
    made = web.post(f"/control/projects/{PROJECT}/factory-drafts", json={**asked, "use_model": False}).json()["draft"]
    # An internal repository may not go to the cloud agents by default; the page says so before anybody approves.
    assert (made["written_by"], made["refusal"]) == ("PERSON", "CLOUD_EGRESS_CLASSIFICATION_REFUSED")


def test_a_folder_without_git_and_an_archived_project_are_refused(root: Path, tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    for projects, code in ((Projects(plain), "PROJECT_HAS_NO_GIT_COMMIT"), (Projects(repository, status="archived"), "PROJECT_IS_ARCHIVED"),
                           (Projects(tmp_path / "gone"), "PROJECT_ROOT_UNAVAILABLE")):
        refused = client(projects, monkeypatch).post(f"/control/projects/{PROJECT}/factory-drafts", json={"goal": "x", "use_model": False})
        assert refused.json()["detail"] == code
