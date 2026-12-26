# SPDX-License-Identifier: AGPL-3.0-only
"""Factory runs on the web are read only: the page shows the state and the command, never answers."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pados.dev_factory.journal import STATE_SCHEMA, Journal
from pados.work_management.common import WorkRefused
from pados.work_management.decisions import _factory
from pados.work_management.factory_view import factory_run, list_factory_runs

RUN = "20261223-0a1b2c3d"


def made(root: Path, name: str = RUN, **change: Any) -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "plan.json").write_text(json.dumps({
        "goal": "Tidy the parser", "repository": "/srv/someone/private/repo", "classification": "INTERNAL",
        "tasks": [{"task_id": "t1", "objective": "Split it"}]}), encoding="utf-8")
    journal = Journal(directory)
    journal.save({"schema": STATE_SCHEMA, "plan_digest": "d", "agent_calls": 3, "branch": "factory/x", "checkpoint": "c",
                  "tasks": {"t1": {"status": "WAITING_DECISION", "attempts": 2, "problem": "tests\u202e failed"}},
                  "decisions": [{"decision_id": "abc123", "task_id": "t1", "kind": "REPAIR_LIMIT", "question": "Go on?",
                                 "options": ["RETRY", "STOP"], "answer": None}], **change})
    journal.event("RUN_CREATED", detail="d")
    return directory


def test_an_open_decision_shows_its_commands_and_no_full_path(tmp_path: Path) -> None:
    made(tmp_path)
    (run,) = list_factory_runs(tmp_path)["runs"]
    assert run["status"] == "WAITING_FOR_DECISION" and run["repository"] == "repo"
    assert run["decisions"][0]["commands"] == [f"pados factory decide {RUN} abc123 RETRY",
                                               f"pados factory decide {RUN} abc123 STOP"]
    assert "someone" not in json.dumps(run, default=str)
    assert "\u202e" not in run["tasks"][0]["problem"]


@pytest.mark.parametrize("change", [{"decision_id": "a; calc"}, {"options": ["RETRY\ncalc"]}, {"options": ["x & y"]}])
def test_text_that_is_no_decision_never_becomes_a_command(tmp_path: Path, change: dict[str, Any]) -> None:
    item = {"decision_id": "abc123", "task_id": "t1", "kind": "REPAIR_LIMIT", "question": "Go on?",
            "options": ["RETRY"], "answer": None, **change}
    made(tmp_path, decisions=[item])
    (run,) = list_factory_runs(tmp_path)["runs"]
    assert run["status"] == "UNREADABLE" and run["decisions"] == []


def test_a_run_without_an_open_decision_names_the_command_that_goes_on(tmp_path: Path) -> None:
    made(tmp_path, decisions=[])
    assert list_factory_runs(tmp_path)["runs"][0]["command"] == f"pados factory run {RUN}"
    done = {"t1": {"status": "DONE", "attempts": 1, "problem": None}}
    made(tmp_path, "20261224-0a1b2c3d", decisions=[], tasks=done)
    newest = list_factory_runs(tmp_path)["runs"][0]
    assert newest["status"] == "FINISHED_FOR_HUMAN_REVIEW" and newest["command"] is None


def test_the_detail_has_the_log_and_the_names_of_the_evidence(tmp_path: Path) -> None:
    directory = made(tmp_path)
    Journal(directory).evidence("t1-check", {"ok": False})
    run = factory_run(tmp_path, RUN)
    assert [event["event"] for event in run["events"]] == ["RUN_CREATED"]
    assert run["evidence"] == ["t1-check.json"] and run["log"] == "VERIFIED"


def test_damage_is_shown_and_not_hidden(tmp_path: Path) -> None:
    directory = made(tmp_path)
    log = directory / "events.jsonl"
    log.write_text(log.read_text(encoding="utf-8").replace("RUN_CREATED", "RUN_CHANGED"), encoding="utf-8")
    assert factory_run(tmp_path, RUN)["log"] == "FACTORY_LOG_CORRUPT"
    (directory / "state.json").write_text("{", encoding="utf-8")
    assert list_factory_runs(tmp_path)["runs"][0]["status"] == "UNREADABLE"
    with pytest.raises(WorkRefused, match="RUN_STATE_UNREADABLE"):
        factory_run(tmp_path, RUN)


@pytest.mark.parametrize("name", ["../secrets", "20261223-0a1b2c3e", "", "x"])
def test_an_unknown_or_crafted_run_id_is_not_found(tmp_path: Path, name: str) -> None:
    made(tmp_path)
    with pytest.raises(WorkRefused, match="RUN_NOT_FOUND"):
        factory_run(tmp_path, name)


def test_no_factory_folder_is_an_empty_list(tmp_path: Path) -> None:
    assert list_factory_runs(None)["runs"] == [] and list_factory_runs(tmp_path / "none")["runs"] == []


@pytest.mark.parametrize(("change", "origin"), [({"started_from": "ISSUE"}, "ISSUE"), ({"started_from": None}, None), ({}, None),
                                                ({"started_from": "something"}, None)])
def test_a_decision_says_when_its_plan_came_from_an_issue(tmp_path: Path, change: dict[str, Any], origin: str | None) -> None:
    made(tmp_path, **change)
    assert list_factory_runs(tmp_path)["runs"][0]["started_from"] == origin
    [item] = _factory(list_factory_runs(tmp_path))
    assert item["evidence"]["started_from"] == origin and item["where"] == "TERMINAL"
