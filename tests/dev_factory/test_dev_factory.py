# SPDX-License-Identifier: AGPL-3.0-only
"""The run logic, against real Git repositories. Agents are scripted and the checks run without a boundary here;
``test_adversarial.py`` and ``test_sandbox.py`` cover isolation."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from factory_support import CHANGES, PASS, Agents, edit, factory, git, make_repository, plan, task

from pados.config import Settings
from pados.connectivity.storage import store_lock
from pados.dev_factory.conversation import Review, parse
from pados.dev_factory.draft import draft_plan
from pados.dev_factory.plan import Check, FactoryError
from pados.dev_factory.runner import Factory
from pados.dev_factory.tree import outside, safe_path
from pados.identity.person import NotConfirmed, confirmed


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path / "repo")


def test_a_run_finishes_dependent_tasks_on_its_own_branch(tmp_path: Path, repository: Path) -> None:
    before = git(repository, "for-each-ref"), git(repository, "status", "--porcelain")
    agents = Agents([edit("a.py", "A = 1\n"), edit("b.py", "B = 2\n")])
    approved = plan(repository, task("second", "b.py", depends_on=["first"], worker="CLAUDE_CODE"), task("first", "a.py"))
    result = factory(tmp_path, approved, agents).advance()
    assert result["status"] == "FINISHED_FOR_HUMAN_REVIEW" and result["merged"] is False
    assert [agent for agent, _ in agents.calls] == ["CODEX", "CLAUDE_CODE", "CLAUDE_CODE", "CODEX"]  # never reviews its own work
    assert agents.calls[2][1]["already_finished_tasks"][0]["task_id"] == "first"  # the hand-over
    assert agents.calls[2][1]["repository"]["all_files"] == ["a.py"]
    assert git(repository, "show", f"{result['branch']}:b.py") == "B = 2"
    assert git(repository, "for-each-ref", "refs/heads/main") in before[0]
    assert (git(repository, "status", "--porcelain"), git(repository, "worktree", "list").count("\n")) == (before[1], 0)
    assert (repository / "a.py").read_text("utf-8") == "A = 0\n"


def test_an_agent_sees_files_only_by_asking(tmp_path: Path, repository: Path) -> None:
    agents = Agents([{"read": ["a.py", "../a.py", str(repository / "a.py"), ".git/config"], "search": ["A = "]}, edit("b.py", "B = 1\n")])
    factory(tmp_path, plan(repository, task("one", "b.py")), agents).advance()
    shown = agents.calls[1][1]["repository"]
    assert shown["file_contents"] == {"a.py": "A = 0\n", "../a.py": "(no such file)", str(repository / "a.py"): "(no such file)",
                                      ".git/config": "(no such file)"}
    assert shown["search_results"] == {"A = ": ["a.py:1: A = 0"]}


def test_a_failed_check_and_a_blocking_review_are_repaired(tmp_path: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = (\n"), edit("a.py", "A = 1\n"), edit("a.py", "A = 2\n")], [CHANGES, PASS])
    result = factory(tmp_path, plan(repository, task("one", "a.py"), max_repairs=2), agents).advance()
    assert result["tasks"] == {"one": "DONE"}
    problems = agents.prompts("fix_this_problem_from_the_previous_attempt")
    assert problems[0] is None and "check 'compiles' failed" in problems[1] and "returns the wrong value" in problems[2]
    assert "+A = 1" in agents.prompts("your_previous_change_which_was_not_kept")[2]


def test_replacements_must_match_exactly_once(tmp_path: Path, repository: Path) -> None:
    def change(old: str) -> dict[str, Any]:
        return {"edits": [{"path": "a.py", "replace": [{"old": old, "new": "A = 7"}]}]}

    agents = Agents([change("missing"), change("A = 0")])
    result = factory(tmp_path, plan(repository, task("one", "a.py"), max_repairs=1), agents).advance()
    assert git(repository, "show", f"{result['branch']}:a.py") == "A = 7"
    assert "occurs 0 times" in agents.prompts("fix_this_problem_from_the_previous_attempt")[1]


def test_exhausted_attempts_ask_a_person_while_other_tasks_go_on(tmp_path: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = (\n"), edit("b.py", "B = 1\n"), edit("a.py", "A = 9\n")])
    made = factory(tmp_path, plan(repository, task("bad", "a.py"), task("good", "b.py")), agents)
    result = made.advance()
    assert (result["status"], result["tasks"]) == ("WAITING_FOR_DECISION", {"bad": "WAITING_DECISION", "good": "DONE"})
    request = result["decisions"][0]
    assert request["kind"] == "ATTEMPTS_EXHAUSTED" and "ACCEPT" not in request["options"]
    with pytest.raises(FactoryError, match="^DECISION_OPTION_INVALID$"):
        made.decide(request["decision_id"], "ACCEPT", decided_by="p", reason="")
    made.decide(request["decision_id"], "RETRY", decided_by="p", reason="close the bracket")
    assert made.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"
    assert "close the bracket" in agents.prompts("fix_this_problem_from_the_previous_attempt")[-1]
    with pytest.raises(FactoryError, match="^DECISION_NOT_OPEN$"):
        made.decide(request["decision_id"], "RETRY", decided_by="p", reason="")


def test_a_high_risk_result_waits_outside_the_branch_until_accepted(tmp_path: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = 1\n"), edit("b.py", "B = 1\n")])
    made = factory(tmp_path, plan(repository, task("risky", "a.py", risk="HIGH"), task("later", "b.py")), agents)
    result = made.advance()
    assert result["tasks"] == {"risky": "WAITING_DECISION", "later": "DONE"}
    assert git(repository, "show", f"{result['branch']}:a.py") == "A = 0"
    done = made.decide(result["decisions"][0]["decision_id"], "ACCEPT", decided_by="p", reason="read it")
    assert done["status"] == "FINISHED_FOR_HUMAN_REVIEW"
    assert git(repository, "show", f"{result['branch']}:a.py") == "A = 1"
    assert git(repository, "show", f"{result['branch']}:b.py") == "B = 1"


def test_a_conflicting_accept_becomes_a_new_question(tmp_path: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = 1\n"), edit("a.py", "A = 2\n")])
    made = factory(tmp_path, plan(repository, task("risky", "a.py", risk="HIGH"), task("later", "a.py")), agents)
    result = made.decide(made.advance()["decisions"][0]["decision_id"], "ACCEPT", decided_by="p", reason="")
    assert [item["kind"] for item in result["decisions"]] == ["RESULT_NO_LONGER_APPLIES"]
    assert git(repository, "show", f"{result['branch']}:a.py") == "A = 2"


@pytest.mark.parametrize("answer", ["", "looks good to me", '{"verdict": "PASS"', {**CHANGES, "verdict": "PASS"},
                                    {"verdict": "CHANGES_REQUIRED", "findings": []}, {}])
def test_an_unusable_review_is_not_a_pass(tmp_path: Path, repository: Path, answer: Any) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py")), Agents([edit("a.py", "A = 1\n")], [answer]))
    assert "no usable verdict" in made.advance()["decisions"][0]["question"]
    assert parse(Review, json.dumps(PASS)) is not None


def test_an_interrupted_attempt_counts_and_is_resumed(tmp_path: Path, repository: Path) -> None:
    agents = Agents([KeyboardInterrupt(), edit("a.py", "A = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py"), max_repairs=1), agents)
    with pytest.raises(KeyboardInterrupt):
        made.advance()
    resumed = Factory(made.journal.directory, made.settings, agent=agents, sandbox=made._sandbox_for)  # a new process
    assert resumed.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"
    assert "interrupted" in agents.prompts("fix_this_problem_from_the_previous_attempt")[1]


def test_interruptions_cannot_repeat_an_attempt_for_ever(tmp_path: Path, repository: Path) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py")), Agents([KeyboardInterrupt()]))
    with pytest.raises(KeyboardInterrupt):
        made.advance()
    assert made.advance()["decisions"][0]["kind"] == "ATTEMPTS_EXHAUSTED"


def test_the_budget_the_lock_and_a_changed_plan_stop_a_run(tmp_path: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py"), task("two", "b.py"), max_agent_calls=2), agents)
    with store_lock(made.journal.lock), pytest.raises(FactoryError, match="^RUN_ALREADY_ACTIVE$"):
        made.advance()
    result = made.advance()
    assert (result["status"], result["tasks"]) == ("STOPPED", {"one": "DONE", "two": "PENDING"})
    saved = made.journal.directory / "plan.json"
    saved.write_text(saved.read_text("utf-8").replace('"b.py"', '"c.py"'), encoding="utf-8")
    with pytest.raises(FactoryError, match="^PLAN_CHANGED_AFTER_APPROVAL$"):
        made.advance()


def test_a_branch_somebody_moved_is_left_alone(tmp_path: Path, repository: Path) -> None:
    made = factory(tmp_path, plan(repository, task("one", "a.py")), Agents([edit("a.py", "A = 1\n")]))
    result = made.advance()
    git(repository, "commit", "--quiet", "--allow-empty", "-m", "mine")
    git(repository, "branch", "--force", result["branch"], "HEAD")
    with pytest.raises(FactoryError, match="^RUN_BRANCH_MOVED$"):
        made.advance()
    assert git(repository, "rev-parse", result["branch"]) == git(repository, "rev-parse", "HEAD")


def test_nothing_starts_without_the_right_approval_or_classification(tmp_path: Path, repository: Path) -> None:
    approved = plan(repository, task("one", "a.py"))
    made = Factory(tmp_path / "home" / "factory" / "r1", Settings(_env_file=None), agent=Agents([]))
    with pytest.raises(FactoryError, match="^PLAN_NOT_APPROVED$"):
        made.start(approved, approved_digest="0" * 64, approved_by="p")
    restricted = plan(repository, task("one", "a.py"), classification="CONFIDENTIAL")
    with pytest.raises(FactoryError, match="^CLOUD_EGRESS_CLASSIFICATION_REFUSED$"):
        made.start(restricted, approved_digest=restricted.digest, approved_by="p")
    assert not made.journal.directory.exists()


def test_approval_needs_a_person_at_a_terminal() -> None:
    with pytest.raises(NotConfirmed, match="^A_PERSON_AT_A_TERMINAL_IS_REQUIRED$"):
        confirmed("Type x: ", "x")


@pytest.mark.parametrize(("change", "code"), [
    ({"paths": ["../x"]}, "TASK_PATH_INVALID"), ({"paths": [".git/hooks/"]}, "TASK_PATH_INVALID"),
    ({"paths": ["C:/x"]}, "TASK_PATH_INVALID"), ({"depends_on": ["one"]}, "PLAN_DEPENDENCY_INVALID"),
    ({"checks": ["missing"]}, "PLAN_CHECK_UNKNOWN"), ({"task_id": "../x"}, "TASK_ID_INVALID")])
def test_a_bad_plan_is_refused(repository: Path, change: dict[str, Any], code: str) -> None:
    with pytest.raises(FactoryError, match=f"^{code}$"):
        plan(repository, task("one", "a.py") | change)


def test_directories_are_matched_whole() -> None:
    assert outside(["src/x.py", "src2/x.py", "a.py", "a.py.bak"], ["src/", "a.py"]) == ("src2/x.py", "a.py.bak")


@pytest.mark.parametrize("path", ["", "/a", "a//b", "../a", "a/..", "a/./b", ".git/config", "a/.GIT/x", "git~1/x", ".git~2", "a\\b", "C:a",
                                  "a:stream", "con", "a/NUL.txt", "a. ", "a.", "a/b ", "x\ny", "a\0b"])
def test_paths_that_could_mean_something_else_are_refused(path: str) -> None:
    assert not safe_path(path)


def test_ordinary_paths_are_accepted() -> None:
    assert all(safe_path(item) for item in ("a.py", ".gitignore", ".github/workflows/x.yml", "中文/檔 案.md", "git/config", "console.py"))


def test_a_local_model_only_proposes_tasks(repository: Path) -> None:
    answer = json.dumps({"tasks": [{"task_id": "one", "objective": "o", "depends_on": [], "paths": ["a.py"], "risk": "LOW",
                                    "checks": ["rm -rf /"], "worker": "x"}], "classification": "PUBLIC"})
    arguments: dict[str, Any] = {"repository": str(repository), "base": "0" * 40, "classification": "INTERNAL", "files": ["a.py"],
                                 "checks": [Check(name="t", argv=("{python}", "-V"))], "python": sys.executable}
    drafted = draft_plan("goal", chat=lambda _m, _s: answer, **arguments)
    assert drafted.classification.value == "INTERNAL" and drafted.tasks[0].checks == ("t",)
    with pytest.raises(FactoryError, match="^DRAFT_UNUSABLE$"):
        draft_plan("goal", chat=lambda _m, _s: "no", **arguments)
