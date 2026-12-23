# SPDX-License-Identifier: AGPL-3.0-only
"""The command line: what a person sees, and that nothing but a person can approve or decide."""
from __future__ import annotations

import json
import sys
from pathlib import Path, PurePath
from typing import Any

import pytest
from factory_support import Agents, NoBoundary, edit, git, make_repository, plan, task
from typer.testing import CliRunner

from pados.dev_factory import cli, runner
from pados.dev_factory.shown import without_places
from pados.identity import person

CLI = CliRunner()


@pytest.fixture
def written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cli, "_runs", lambda: tmp_path / "home" / "factory")
    repository = make_repository(tmp_path / "repo")
    path = tmp_path / "plan.json"
    path.write_text(plan(repository, task("one", "a.py", risk="HIGH")).model_dump_json(by_alias=True), encoding="utf-8")
    return path


def _typed(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda prompt: answer(prompt) if callable(answer) else answer)
    monkeypatch.setattr(person, "_account", lambda: "someone")


def _as_asked(prompt: str) -> str:
    return prompt.removeprefix("Type ").split(" to ")[0].strip("'") + "\n"


def test_piped_input_can_neither_approve_nor_decide(written: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    digest = json.loads(CLI.invoke(cli.factory_app, ["show", str(written)]).stdout)["digest"]
    refused = CLI.invoke(cli.factory_app, ["start", str(written)], input=f"{digest[:8]}\n")
    assert refused.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in refused.output
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize("answer", ["", "yes\n", "00000000\n"])
def test_the_exact_word_is_needed(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    _typed(monkeypatch, answer)
    with pytest.raises(person.NotConfirmed, match="^CONFIRMATION_MISMATCH$"):
        person.confirmed("Type abc: ", "abc")


def test_a_terminal_that_fails_is_no_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_prompt: str) -> str:
        raise OSError

    _typed(monkeypatch, broken)
    with pytest.raises(person.NotConfirmed, match="^A_PERSON_AT_A_TERMINAL_IS_REQUIRED$"):
        person.confirmed("Type abc: ", "abc")


def test_the_account_is_the_operating_systems(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("USER", "USERNAME", "LOGNAME"):
        monkeypatch.setenv(name, "somebody-else")
    assert person._account() and "somebody-else" not in person._account()


def test_a_run_from_approval_to_decision(written: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _typed(monkeypatch, _as_asked)
    agents = Agents([edit("a.py", "A = 1\n")])
    made = runner.Factory
    monkeypatch.setattr(cli, "Factory", lambda directory, settings: made(directory, settings, agent=agents,
                                                                         sandbox=lambda _plan, _work: NoBoundary()))
    started = CLI.invoke(cli.factory_app, ["start", str(written)])
    assert started.exit_code == 0 and sys.executable.replace("\\", "\\\\") in started.stdout
    run_id = json.loads(started.stdout[started.stdout.rindex('{\n  "run_id"'):])["run_id"]
    waiting = json.loads(CLI.invoke(cli.factory_app, ["run", run_id]).stdout)
    assert waiting["status"] == "WAITING_FOR_DECISION"
    decision = waiting["decisions"][0]["decision_id"]
    unknown = CLI.invoke(cli.factory_app, ["decide", run_id, "nothing", "ACCEPT"])
    assert unknown.exit_code == 1 and "DECISION_NOT_OPEN" in unknown.output
    assert CLI.invoke(cli.factory_app, ["decide", run_id, decision, "ACCEPT"]).exit_code == 0
    [after] = json.loads(CLI.invoke(cli.factory_app, ["status"]).stdout)
    assert after["tasks"] == {"one": "DONE"}
    assert git(tmp_path / "repo", "show", f"{after['branch']}:a.py") == "A = 1"


@pytest.mark.parametrize("run_id", ["../../x", "20261223-00000000", ""])
def test_an_unknown_run_is_refused(written: Path, run_id: str) -> None:
    result = CLI.invoke(cli.factory_app, ["run", run_id])
    assert result.exit_code == 1 and "RUN_NOT_FOUND" in result.output


UNSEEN = "\u202eabc\u202c x\u200by \ufe01\u3164\U000e0041"  # direction, zero width, variation selector, filler, tag


def test_what_a_person_approves_is_what_the_worker_gets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Characters that nobody can see are shown as escapes before the approval, and reach the worker unchanged."""
    monkeypatch.setattr(cli, "_runs", lambda: tmp_path / "home" / "factory")
    repository, path = make_repository(tmp_path / "repo"), tmp_path / "plan.json"
    objective = f"Set the value in a.py {UNSEEN}"
    path.write_text(plan(repository, task("one", "a.py", objective=objective), goal=UNSEEN).model_dump_json(by_alias=True), encoding="utf-8")
    _typed(monkeypatch, _as_asked)
    agents, made = Agents([edit("a.py", "A = 1\n")]), runner.Factory
    monkeypatch.setattr(cli, "Factory", lambda directory, settings: made(directory, settings, agent=agents,
                                                                         sandbox=lambda _plan, _work: NoBoundary()))
    started = CLI.invoke(cli.factory_app, ["start", str(path)]).stdout
    assert not set(UNSEEN) & set(started) - set("abcxy ")
    approved, _, rest = started.partition('\n}\n')
    assert json.loads(approved + "\n}")["tasks"][0]["objective"] == objective
    assert "\\u202e" in started and "\\u200b" in started and "\\ufe01" in started and "\\udb40\\udc41" in started
    CLI.invoke(cli.factory_app, ["run", json.loads(rest)["run_id"]])
    assert agents.prompts("task")[0] == objective and agents.prompts("goal_of_the_whole_run") == [UNSEEN]


def test_text_of_an_agent_cannot_steer_the_terminal(capsys: pytest.CaptureFixture[str]) -> None:
    cli._show({"question": "a\u009b2J\u202e\x1b[0m 中文"})
    shown = capsys.readouterr().out
    assert "中文" in shown and all(item.isprintable() or item in "\r\n" for item in shown)
    assert json.loads(shown) == {"question": "a\u009b2J\u202e\x1b[0m 中文"}


def test_every_limit_of_the_plan_is_shown_before_the_approval(tmp_path: Path) -> None:
    made = plan(make_repository(tmp_path / "repo"), task("one", "a.py"))
    shown = cli.describe(made)
    assert {item["timeout_seconds"] for item in shown["checks"].values()} == {check.timeout_seconds for check in made.checks}
    assert (shown["agent_timeout_seconds"], shown["check_memory_mib"], shown["max_agent_calls"]) == (
        made.agent_timeout_seconds, made.check_memory_mib, made.max_agent_calls)


def test_folders_of_this_computer_are_named_by_a_word() -> None:
    for home, said in ((r"E:\People\jo.doe", r"E:\People\jo.doe\x e:/people/Jo.Doe/y 'E:\\People\\jo.doe\\z' D:\kept"), ("/people/jo", "/people/jo/x /srv/kept")):
        shown = without_places(said, {PurePath(home): "<home>"})
        assert "jo" not in shown.lower() and "<home>" in shown and "kept" in shown
