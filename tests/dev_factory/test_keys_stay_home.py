# SPDX-License-Identifier: AGPL-3.0-only
"""A key that is in the repository already never reaches an agent, and the person is told which file holds it."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from factory_support import Agents, edit, factory, git, make_repository, plan, task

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
        assert any(line.startswith("old.py:") and "credential" in line for line in shown["search_results"]["NAME"])
        assert "plain.py:1: NAME = 'y'" in shown["search_results"]["NAME"]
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
