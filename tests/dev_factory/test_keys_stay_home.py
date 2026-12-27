# SPDX-License-Identifier: AGPL-3.0-only
"""A key that is in the repository already never reaches an agent, and the person is told which file holds it."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from factory_support import Agents, edit, factory, git, make_repository, plan, task

from pados.dev_factory.conversation import Shelf
from pados.dev_factory.journal import PENDING, with_task
from pados.dev_factory.tree import Repository

KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
BODY = "MIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tPf9Cnzj4p4WGeKLs1Pt8Qu"
PEM = f"-----BEGIN RSA PRIVATE {'KEY'}-----\n{BODY}\n-----END RSA PRIVATE {'KEY'}-----\n"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = make_repository(tmp_path / "repo")
    (root / "old.py").write_bytes(f"NAME = 'x'\nID = '{KEY}'\n".encode())
    (root / "server.pem").write_bytes(PEM.encode())
    (root / "plain.py").write_bytes(b"NAME = 'y'\n")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "old")
    return root


def _sent(agents: Agents) -> str:
    return json.dumps([asked for _, asked in agents.calls])


def test_a_worker_and_a_reviewer_who_ask_get_the_name_and_not_the_key(tmp_path: Path, repository: Path) -> None:
    look = {"read": ["old.py", "server.pem", "plain.py"], "search": [KEY[:4], "MII", "NAME"]}
    agents = Agents([look, edit("a.py", "A = 1\n")], [look])
    made = factory(tmp_path, plan(repository, task("one", "a.py")), agents)
    assert made.advance()["tasks"] == {"one": "DONE"}  # the rest of the project stays usable
    assert KEY not in _sent(agents) and BODY not in _sent(agents)
    for key in ("repository", "repository_with_the_change"):
        shown = agents.prompts(key)[-1]
        assert "credential" in shown["file_contents"]["old.py"] and shown["file_contents"]["plain.py"] == "NAME = 'y'\n"
        assert shown["not_searched_because_they_hold_text_shaped_like_a_credential"] == ["old.py", "server.pem"]
        assert shown["search_results"] == {KEY[:4]: [], "MII": [], "NAME": ["plain.py:1: NAME = 'y'"]}
    log = (made.journal.directory / "events.jsonl").read_text(encoding="utf-8")
    assert log.count("FILE_WITHHELD") == 4 and "old.py" in log and KEY not in log  # two files, for the worker and for the reviewer


def test_the_files_of_the_task_are_not_shown_unasked(tmp_path: Path, repository: Path) -> None:
    agents = Agents([{"cannot": "old.py is not shown"}])
    factory(tmp_path, plan(repository, task("one", "old.py")), agents).advance()
    assert len(agents.calls) == 1 and KEY not in _sent(agents)


@pytest.mark.parametrize("content", [None, "NAME = 'x'\n"], ids=["deleted", "taken-out"])
def test_a_removed_key_is_not_sent_to_the_reviewer_or_back_to_the_worker(tmp_path: Path, repository: Path, content: str | None) -> None:
    agents = Agents([edit("old.py", content)] * 2)
    result = factory(tmp_path, plan(repository, task("one", "old.py"), max_repairs=1), agents).advance()
    question = result["decisions"][0]["question"]
    assert "old.py" in question and "yourself" in question and KEY not in question
    assert agents.prompts("complete_diff") == [] and len(agents.calls) == 2 and KEY not in _sent(agents)


def test_a_search_does_not_tell_what_is_in_a_file_that_is_not_shown(tmp_path: Path, repository: Path) -> None:
    def seen(name: str) -> dict[str, object]:
        (repository / "old.py").write_bytes(f"NAME = '{name}'\nID = '{KEY}'\n".encode())
        git(repository, "commit", "--quiet", "--all", "-m", name)
        opened = Repository.open(repository, "r", tmp_path)
        shelf = Shelf(opened, opened.tree_of("HEAD"))
        shelf.search(["Alice"])
        return shelf.described()

    first, second = seen("Alice"), seen("Bob")
    assert first == second and "old.py" in json.dumps(first["not_searched_because_they_hold_text_shaped_like_a_credential"])


_REMOVED = {"key": ("old.py", f"-ID = '{KEY}'"), "lines-of-a-private-key": ("server.pem", f"-{BODY}")}


@pytest.mark.parametrize("which", _REMOVED)
@pytest.mark.parametrize("asked_by_a_person", [False, True])
def test_what_an_earlier_version_saved_is_not_sent_again(tmp_path: Path, repository: Path, which: str, asked_by_a_person: bool) -> None:
    path, line = _REMOVED[which]
    agents = Agents([edit(path, "x = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", path), max_repairs=1), agents)
    problem = "A person asked for another attempt: smaller" if asked_by_a_person else f"The review says: remove {line} completely"
    made.journal.save(with_task(made.journal.state(), "one", status=PENDING, attempts=1, problem=problem,
                                previous=f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -2 +1,0 @@\n{line}\n"))
    made.advance()
    assert KEY not in _sent(agents) and BODY not in _sent(agents)
    [previous], [told] = (agents.prompts(key) for key in ("your_previous_change_which_was_not_kept",
                                                          "fix_this_problem_from_the_previous_attempt"))
    assert "earlier version" in previous and told == (problem if asked_by_a_person else previous)
    [event] = [item for item in made.journal.events() if item["event"] == "PREVIOUS_CHANGE_WITHHELD"]
    assert path in event["detail"] and KEY not in event["detail"]


def test_a_saved_problem_with_a_key_is_not_sent_and_a_plain_change_is(tmp_path: Path, repository: Path) -> None:
    agents = Agents([edit("a.py", "A = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py"), max_repairs=1), agents)
    change = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-A = 0\n+A = 3\n"
    made.journal.save(with_task(made.journal.state(), "one", status=PENDING, attempts=1, problem=f"it prints {KEY}", previous=change))
    made.advance()
    assert KEY not in _sent(agents) and agents.prompts("your_previous_change_which_was_not_kept") == [change]
    assert [item["task_id"] for item in made.journal.events() if item["event"] == "PROBLEM_WITHHELD"] == ["one"]
