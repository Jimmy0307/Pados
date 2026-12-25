# SPDX-License-Identifier: AGPL-3.0-only
"""``pados factory pr``: a finished run becomes a draft pull request, with a fake ``gh`` and a local bare repository.

GitHub is never contacted: only the address of the remote and the allowed protocol are replaced. The pushes are real."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil  # type: ignore[import-untyped]
import pytest
from factory_support import Agents, NoBoundary, edit, git, make_repository, plan, task
from typer.testing import CliRunner

from pados.config import Settings
from pados.dev_factory import cli, control, project_level, pull_request
from pados.dev_factory.journal import FROM_ISSUE
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.project_level import Project
from pados.dev_factory.runner import Factory
from pados.dev_factory.tree import Repository
from pados.enterprise.classification import DataClassification as Level
from pados.factory_desk.run_detail import run_detail
from pados.identity import person

RUN = "20261224-0a1b2c3d"
BRANCH = f"pados-factory/{RUN}/main"
URL = "https://github.com/acme/tool/pull/7"
CLI = CliRunner()


class Hub:
    """The repository of a person, its remote and the fake GitHub."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.remote, self.programs = folder, folder / "remote.git", folder / "programs"
        self.repository = make_repository(folder / "repo")
        git(self.repository, "init", "--quiet", "--bare", str(self.remote))
        git(self.repository, "push", "--quiet", str(self.remote), "HEAD:refs/heads/trunk")
        git(self.repository, "remote", "add", "origin", "git@github.com:acme/tool.git")
        self.programs.mkdir()
        shutil.copy(Path(__file__).with_name("fake_gh.py"), self.programs)
        if sys.platform == "win32":
            (self.programs / "gh.cmd").write_text(f'@"{sys.executable}" "%~dp0fake_gh.py" %*\n', encoding="utf-8")
        else:
            (self.programs / "gh").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/fake_gh.py" "$@"\n', encoding="utf-8")
            (self.programs / "gh").chmod(0o755)
        self.answers: dict[str, Any] = {}
        self.about()

    def about(self, **change: Any) -> None:
        self.say("repo view", {"id": "R_1", "nameWithOwner": "acme/tool", "visibility": "PRIVATE", "isArchived": False,
                               "defaultBranchRef": {"name": "trunk"}, **change})
        self.say("pr list", [])
        self.say("pr create", URL)

    def say(self, call: str, answer: Any) -> None:
        self.answers = {**self.answers, call: answer}
        (self.programs / "gh.json").write_text(json.dumps(self.answers), encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        found = self.programs / "calls.jsonl"
        return [json.loads(line) for line in found.read_text(encoding="utf-8").splitlines()] if found.exists() else []

    def branches(self) -> dict[str, str]:
        lines = git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
        return {line.split()[0]: line.split()[1] for line in lines}

    def run(self, content: str = "A = 1\n", **change: Any) -> Factory:
        made = Factory(self.folder / "home" / "factory" / RUN, Settings(_env_file=None), agent=Agents([edit("a.py", content)]),
                       sandbox=lambda _plan, _work: NoBoundary())
        approved = plan(self.repository, task("one", "a.py"), **change)
        made.start(approved, approved_digest=approved.digest, approved_by="someone")
        made.advance()
        return made


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    made = Hub(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join([str(made.programs), os.environ["PATH"]]))
    monkeypatch.setattr(pull_request, "_address", lambda _name: str(made.remote))
    monkeypatch.setattr(pull_request, "PROTOCOL", "file")
    monkeypatch.setattr(cli, "_runs", lambda: tmp_path / "home" / "factory")
    return made


@pytest.fixture
def typing(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def types(words: str | None = None, before: Callable[[], object] = lambda: None) -> None:
        def typed(prompt: str) -> str:
            before()
            return words if words is not None else prompt.split("'")[1]

        monkeypatch.setattr(person, "_at_terminal", lambda: True)
        monkeypatch.setattr(person, "_typed", typed)
        monkeypatch.setattr(person, "_account", lambda: "someone")

    return types


def registered(hub: Hub, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]) -> Callable[[], None]:
    """A public project of the repository; the returned function is the person who changes it."""
    now = {"level": Level.PUBLIC, "archived": False}

    def read(_settings: Settings) -> tuple[Project, ...]:
        if now.get("away"):
            raise FactoryError(project_level.UNREADABLE)
        return () if now.get("gone") else (Project("p1", str(hub.repository), now["level"], now["archived"]),)

    monkeypatch.setattr(project_level, "read_projects", read)
    return lambda: now.update(change)


def ask() -> Any:
    return CLI.invoke(cli.factory_app, ["pr", RUN])


def refused(code: str, hub: Hub) -> None:
    """The refusal, with nothing pushed and no pull request asked for."""
    before = hub.branches()
    result = ask()
    assert result.exit_code == 1 and f"REFUSED {code}" in result.output, result.output
    assert hub.branches() == before and not [item for item in hub.calls() if item["arguments"][:2] == ["pr", "create"]]


def test_a_finished_run_becomes_one_branch_and_one_draft(hub: Hub, typing: Callable[..., None]) -> None:
    made = hub.run(goal="Fix the value for @somebody, closes #12")
    git(hub.repository, "tag", "private-tag")
    git(hub.repository, "branch", "private-branch")
    trunk = hub.branches()["refs/heads/trunk"]
    typing()
    result = ask()
    assert result.exit_code == 0, result.output
    commit = made.journal.state()["checkpoint"]
    for shown in ("acme/tool", "PRIVATE", "trunk", BRANCH, commit, '"a.py"', "Nothing is merged", "GitHub can run this code"):
        assert shown in result.output
    assert hub.branches() == {"refs/heads/trunk": trunk, f"refs/heads/{BRANCH}": commit}
    calls = hub.calls()
    assert [item["arguments"][:2] for item in calls] == [["repo", "view"]] * 3 + [["pr", "list"], ["pr", "create"]]
    sent = calls[-1]["arguments"]
    assert "--draft" in sent and sent[sent.index("--base") + 1] == "trunk" and sent[sent.index("--head") + 1] == BRANCH
    assert "```text\nFix the value for @somebody, closes #12\n```" in calls[-1]["body"]  # inside a code block nobody is notified
    message = git(hub.repository, "log", "-1", "--format=%B", commit)
    assert message.startswith("one: change by the development factory") and "@" not in message and message.splitlines()[0] in result.output
    assert "someone" not in json.dumps(calls) and str(hub.folder) not in calls[-1]["body"]
    assert run_detail(cli._runs(), RUN)["pull_request"]["url"] == URL
    assert [item["event"] for item in made.journal.events()][-3:] == ["PULL_REQUEST_CONFIRMED", "BRANCH_PUSHED", "PULL_REQUEST_CREATED"]
    assert "PULL_REQUEST_EXISTS" in ask().output


def test_it_needs_a_person_and_the_right_words(hub: Hub, typing: Callable[..., None]) -> None:
    hub.run()
    refused("A_PERSON_AT_A_TERMINAL_IS_REQUIRED", hub)
    typing("yes")
    refused("CONFIRMATION_MISMATCH", hub)


def test_an_answer_of_github_has_a_limit(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    hub.run()
    typing()
    hub.say("repo view", "ENDLESS")
    refused("GITHUB_ANSWER_TOO_LARGE", hub)  # nothing was pushed
    hub.about()
    hub.say("pr list", "ENDLESS")  # asked after the push; the next attempt goes on from there
    assert "REFUSED GITHUB_ANSWER_TOO_LARGE" in ask().output and not [item for item in hub.calls() if item["arguments"][:2] == ["pr", "create"]]


def _is_gone(noted: Path) -> bool:
    """Windows shows the number of a process that has ended for as long as anybody still holds a handle to it."""
    child, deadline = int(noted.read_text(encoding="utf-8")), time.monotonic() + 5
    while psutil.pid_exists(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not psutil.pid_exists(child)


@pytest.mark.parametrize("answer", ["SILENT", {"nameWithOwner": "acme/tool"}])
def test_a_child_of_gh_that_keeps_its_output_open_does_not_outlive_the_call(hub: Hub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: Any) -> None:
    """The program itself is late, or it has answered and is gone. Without a limit each case takes the 25 seconds of the stand-in."""
    monkeypatch.setattr(pull_request, "ANSWER_SECONDS", 5)
    hub.say("child", "STAYS")
    hub.say("repo view", answer)
    github, began = pull_request.GitHub(tmp_path), time.monotonic()
    if answer == "SILENT":
        with pytest.raises(FactoryError, match="^TOO_LATE$"):
            github.call("repo", "view", code="TOO_LATE")
    else:
        assert json.loads(github.call("repo", "view", code="TOO_LATE")) == answer
    assert time.monotonic() - began < 20 and _is_gone(hub.programs / "child.pid")


def test_a_gh_that_can_not_start_gives_the_code_of_the_call(hub: Hub, tmp_path: Path) -> None:
    github = pull_request.GitHub(tmp_path)
    github.program = str(tmp_path / "gone.exe")
    with pytest.raises(FactoryError, match="^GITHUB_REPOSITORY_UNAVAILABLE$"):
        github.about("acme/tool")


def _started_from_an_issue(made: Factory) -> None:
    made.journal.save({**made.journal.state(), "started_from": "ISSUE"})


@pytest.fixture
def said(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the terminal was given, in order. A test adds the moment when the person is asked."""
    lines: list[str] = []
    monkeypatch.setattr(cli, "say", lines.append)
    return lines


@pytest.mark.parametrize("from_issue", [True, False])
def test_the_confirmation_says_that_the_plan_came_from_an_issue(hub: Hub, typing: Callable[..., None], said: list[str], from_issue: bool) -> None:
    made = hub.run()
    if from_issue:
        _started_from_an_issue(made)
    typing(before=lambda: said.append("ASKED"))
    assert ask().exit_code == 0
    assert (said[said.index("ASKED") - 1] == FROM_ISSUE) is from_issue


@pytest.mark.parametrize("from_issue", [True, False])
def test_a_decision_says_that_the_plan_came_from_an_issue(hub: Hub, typing: Callable[..., None], said: list[str], from_issue: bool) -> None:
    made = hub.run(tasks=[task("one", "a.py", risk="HIGH")])
    [open_one] = made.summary()["decisions"]
    if from_issue:
        _started_from_an_issue(made)
    typing(before=lambda: said.append("ASKED"))
    result = CLI.invoke(cli.factory_app, ["decide", RUN, open_one["decision_id"], "ACCEPT"])
    assert result.exit_code == 0, result.output
    assert (said[said.index("ASKED") - 1] == FROM_ISSUE) is from_issue


def test_a_run_discarded_while_the_person_reads_is_not_pushed(hub: Hub, typing: Callable[..., None]) -> None:
    made = hub.run()
    typing(before=lambda: control.want(made.journal.directory, control.DISCARDED))
    refused("RUN_DISCARDED", hub)


@pytest.mark.parametrize(("about", "code"), [
    ({"isArchived": True}, "GITHUB_REPOSITORY_IS_ARCHIVED"), ({"defaultBranchRef": {"name": BRANCH}}, "BRANCH_IS_THE_DEFAULT_BRANCH"),
    ({"defaultBranchRef": None}, "GITHUB_ANSWER_UNREADABLE"), ({"nameWithOwner": "../evil"}, "GITHUB_ANSWER_UNREADABLE"),
    ({"defaultBranchRef": {"name": "gone"}}, "GITHUB_NOT_REACHED")])
def test_what_github_says_can_refuse_it(hub: Hub, typing: Callable[..., None], about: dict[str, Any], code: str) -> None:
    hub.run()
    hub.about(**about)
    typing()
    refused(code, hub)


def test_internal_code_does_not_go_to_a_public_repository(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION", "INTERNAL")
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None))  # the shared one was read before
    hub.run(classification="INTERNAL")
    hub.about(visibility="PUBLIC")
    typing()
    refused("REPOSITORY_IS_PUBLIC_AND_THE_CODE_IS_NOT", hub)


@pytest.mark.parametrize("origin", ["https://gitlab.com/acme/tool.git", "https://github.com.evil.example/acme/tool", "ext::sh -c x", "--upload-pack=x", ""])
def test_only_an_origin_on_github_is_used(hub: Hub, typing: Callable[..., None], origin: str) -> None:
    hub.run()
    git(hub.repository, "config", "remote.origin.url", origin)
    typing()
    refused("ORIGIN_IS_NOT_GITHUB", hub)


def test_an_earlier_private_commit_does_not_travel_along(hub: Hub, typing: Callable[..., None]) -> None:
    (hub.repository / "private.txt").write_text("not pushed yet", encoding="utf-8")
    git(hub.repository, "add", "-A")
    git(hub.repository, "commit", "--quiet", "-m", "private")
    hub.run()
    typing()
    refused("BASE_NOT_ON_GITHUB", hub)


def test_a_branch_of_somebody_else_is_never_overwritten(hub: Hub, typing: Callable[..., None]) -> None:
    hub.run()
    git(hub.repository, "push", "--quiet", str(hub.remote), f"HEAD:refs/heads/{BRANCH}")
    typing()
    refused("BRANCH_EXISTS_ON_GITHUB", hub)


def test_a_branch_that_appears_at_the_last_moment_is_not_forced(hub: Hub, typing: Callable[..., None], tmp_path: Path) -> None:
    hub.run()
    other = git(hub.repository, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "of somebody else")
    typing(before=lambda: git(hub.repository, "push", "--quiet", str(hub.remote), f"{other}:refs/heads/{BRANCH}"))
    assert "REFUSED PUSH_REFUSED" in ask().output and hub.branches()[f"refs/heads/{BRANCH}"] == other


def test_a_run_that_waits_or_a_moved_branch_is_refused(hub: Hub, typing: Callable[..., None]) -> None:
    made = hub.run()
    typing()
    git(hub.repository, "update-ref", f"refs/heads/{BRANCH}", "HEAD")
    refused("RUN_BRANCH_MOVED", hub)
    state = made.journal.state()
    made.journal.save({**state, "tasks": {"one": {**state["tasks"]["one"], "status": "WAITING"}}})
    refused("RUN_NOT_FINISHED", hub)


def test_a_key_in_the_history_is_refused(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pados.dev_factory.runner.secret_shaped", lambda _contents: False)  # as if the first search had missed it
    hub.run("KEY = 'AKIA" + "ABCDEFGHIJKLMNOP'\n")
    typing()
    refused("CHANGE_HOLDS_A_KEY", hub)


def test_a_failed_request_can_be_repeated_after_the_push(hub: Hub, typing: Callable[..., None]) -> None:
    commit = hub.run().journal.state()["checkpoint"]
    hub.say("pr create", None)
    typing()
    assert "PULL_REQUEST_NOT_CREATED" in ask().output and f"refs/heads/{BRANCH}" in hub.branches()
    ours = {"url": URL, "isDraft": True, "baseRefName": "trunk", "headRefOid": commit, "isCrossRepository": False}
    for other in ({"isDraft": False}, {"baseRefName": "main"}, {"headRefOid": "0" * 40}):
        hub.say("pr list", [{**ours, **other}])
        assert "ANOTHER_PULL_REQUEST_EXISTS" in ask().output
    fork = {**ours, "url": URL.replace("7", "8"), "isCrossRepository": True}
    hub.say("pr list", [fork, ours])  # GitHub had made it after all; a fork used the same name
    assert ask().exit_code == 0 and run_detail(cli._runs(), RUN)["pull_request"]["url"] == URL


def test_without_the_program_it_says_which_one_is_missing(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    hub.run()
    real = pull_request.trusted_program

    def missing(name: str, project: object = ()) -> str:
        return real(name if name != "gh" else "no-such-gh")

    monkeypatch.setattr(pull_request, "trusted_program", missing)
    typing()
    assert "NO-SUCH-GH_NOT_INSTALLED" in ask().output


def test_the_program_gets_its_sign_in_and_none_of_the_servers_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_DB_PASSWORD", "x")
    monkeypatch.setenv("GH_TOKEN", "y")
    passed = pull_request.GitHub.environment()
    assert "PADOS_DB_PASSWORD" not in passed and passed["GH_TOKEN"] == "y" and passed["GH_HOST"] == "github.com"


HELD = [({"level": Level.CONFIDENTIAL}, "PROJECT_LEVEL_RAISED"), ({"archived": True}, "PROJECT_IS_ARCHIVED"),
        ({"gone": True}, "PROJECT_DELETED"), ({"away": True}, "PROJECT_LEVEL_UNREADABLE")]


@pytest.mark.parametrize(("change", "code"), HELD)
def test_a_project_that_changed_after_the_run_is_not_published(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch,
                                                              change: dict[str, Any], code: str) -> None:
    happens = registered(hub, monkeypatch, change)
    hub.run()
    happens()
    typing()
    refused(code, hub)
    assert hub.calls() == []  # GitHub was not even asked


@pytest.mark.parametrize(("change", "code"), HELD)
def test_a_project_that_changes_while_the_person_reads_is_not_pushed(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch,
                                                                    change: dict[str, Any], code: str) -> None:
    happens = registered(hub, monkeypatch, change)
    hub.run()
    typing(before=happens)
    refused(code, hub)


def test_the_level_of_the_project_decides_about_a_public_repository(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION="INTERNAL"))
    happens = registered(hub, monkeypatch, {"level": Level.INTERNAL})
    hub.about(visibility="PUBLIC")
    hub.run()
    typing(before=happens)
    refused("REPOSITORY_IS_PUBLIC_AND_THE_CODE_IS_NOT", hub)


def test_a_project_that_changes_during_the_push_gets_no_pull_request(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    happens, push = registered(hub, monkeypatch, {"level": Level.CONFIDENTIAL}), pull_request.Outbox.push
    hub.run()
    typing()

    def slow(*arguments: Any) -> None:
        push(*arguments)
        happens()

    monkeypatch.setattr(pull_request.Outbox, "push", slow)
    assert "REFUSED PROJECT_LEVEL_RAISED" in ask().output
    assert not [item for item in hub.calls() if item["arguments"][:2] == ["pr", "create"]]


CHANGED_THERE = [({"visibility": "PUBLIC"}, "REPOSITORY_IS_PUBLIC_AND_THE_CODE_IS_NOT"), ({"isArchived": True}, "GITHUB_REPOSITORY_IS_ARCHIVED"),
                 ({"nameWithOwner": "acme/other"}, "GITHUB_REPOSITORY_CHANGED"), ({"id": "R_2"}, "GITHUB_REPOSITORY_CHANGED"),
                 ({"defaultBranchRef": {"name": "main"}}, "GITHUB_REPOSITORY_CHANGED")]


def internal(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION", "INTERNAL")
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None))
    hub.run(classification="INTERNAL")


@pytest.mark.parametrize(("about", "code"), CHANGED_THERE)
def test_a_repository_that_changes_while_the_person_reads_gets_nothing(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch,
                                                                      about: dict[str, Any], code: str) -> None:
    internal(hub, monkeypatch)
    typing(before=lambda: hub.about(**about))
    refused(code, hub)


@pytest.mark.parametrize(("about", "code"), CHANGED_THERE)
def test_a_repository_that_changes_during_the_push_gets_no_pull_request(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch,
                                                                       about: dict[str, Any], code: str) -> None:
    internal(hub, monkeypatch)
    typing()
    push = pull_request.Outbox.push

    def slow(*arguments: Any) -> None:
        push(*arguments)
        hub.about(**about)

    monkeypatch.setattr(pull_request.Outbox, "push", slow)
    assert f"REFUSED {code}" in ask().output
    assert not [item for item in hub.calls() if item["arguments"][:2] == ["pr", "create"]]


def test_public_code_is_not_sent_either_when_the_person_saw_a_private_repository(hub: Hub, typing: Callable[..., None]) -> None:
    hub.run()
    typing(before=lambda: hub.about(visibility="PUBLIC"))
    refused("GITHUB_REPOSITORY_CHANGED", hub)


@pytest.mark.parametrize("path", [".github/workflows/x.yml", ".GitHub/actions/a/run.sh", "tools/action.yaml", "CODEOWNERS", "docs/CODEOWNERS",
                                  ".gitmodules", "sub/.gitattributes", ".lfsconfig", ".devcontainer/setup.sh", ".circleci/config.yml", "ci/Jenkinsfile"])
def test_what_steers_github_is_named(path: str) -> None:
    assert pull_request.steering((path, "src/a.py")) == (path,)
    assert pull_request.steering(("src/github/workflows.py", "docs/action.md", "tests/a.py")) == ()


def test_a_change_of_what_github_runs_is_not_sent(hub: Hub, typing: Callable[..., None], monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when a later commit of the run took it out again."""
    made = Factory(hub.folder / "home" / "factory" / RUN, Settings(_env_file=None), sandbox=lambda _plan, _work: NoBoundary(),
                   agent=Agents([edit(".github/workflows/x.yml", "on: push\n"), edit(".github/workflows/x.yml", None), edit("a.py", "A = 1\n")]))
    approved = plan(hub.repository, task("one", ".github/workflows/x.yml"), task("two", ".github/workflows/x.yml", depends_on=["one"]),
                    task("three", "a.py", depends_on=["two"]))
    made.start(approved, approved_digest=approved.digest, approved_by="someone")
    assert made.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"
    typing()
    refused("CHANGE_STEERS_GITHUB", hub)


@pytest.mark.parametrize("where", ["goal", "objective"])
def test_a_key_in_the_text_of_the_request_is_not_sent(hub: Hub, typing: Callable[..., None], where: str) -> None:
    key = "ghp_" + "A1b2" * 10
    made = Factory(hub.folder / "home" / "factory" / RUN, Settings(_env_file=None), sandbox=lambda _plan, _work: NoBoundary(),
                   agent=Agents([edit("a.py", "A = 1\n")]))
    approved = plan(hub.repository, task("one", "a.py", **({"objective": f"Use {key}"} if where == "objective" else {})),
                    **({"goal": f"Use {key}"} if where == "goal" else {}))
    made.start(approved, approved_digest=approved.digest, approved_by="someone")
    made.advance()
    typing()
    refused("PULL_REQUEST_TEXT_HOLDS_A_KEY", hub)


@pytest.mark.parametrize("last", ["raise SystemExit(0)", "time.sleep(120)"], ids=["git returns", "git never returns"])
def test_what_git_started_ends_with_it(hub: Hub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, last: str) -> None:
    """A credential helper or a transport of git can live on and keep the output open; neither may hold PADOS or go on."""
    script, noted = tmp_path / "starts.py", tmp_path / "started.pid"
    script.write_text(
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"pathlib.Path({str(noted)!r}).write_text(str(child.pid))\n{last}\n", encoding="utf-8")
    alias = f"alias.starts=!{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(script.as_posix())}"
    outbox = pull_request.Outbox(tmp_path, Repository(hub.repository / ".git", "main", tmp_path / "index", dict(os.environ)), "gh")
    monkeypatch.setattr(pull_request, "GIT_SECONDS", 15)
    began = time.monotonic()
    if last.startswith("raise"):
        assert outbox._run("-c", alias, "starts", code="PUSH_REFUSED") == ""
    else:
        with pytest.raises(FactoryError, match="PUSH_REFUSED"):
            outbox._run("-c", alias, "starts", code="PUSH_REFUSED")
    assert time.monotonic() - began < 60
    assert _is_gone(noted)  # its own 120 seconds are not over
