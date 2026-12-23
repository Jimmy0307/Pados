# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Tasks proposed by a model: nothing is stored before a person saves chosen rows, on PostgreSQL (rolled back)."""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pados.local_question.service import Answer, QuestionFailed
from pados.work_kinds.registry import discover
from pados.work_management import suggestions
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk  # noqa: F401
from tests.integration.test_work_overviews_postgres import client  # noqa: F401


def proposed(key: str, title: str, kind: str = "MANUAL", needs: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"id": key, "title": title, "description": "Look at it.", "kind": kind, "depends_on": list(needs)}


def answers(monkeypatch: pytest.MonkeyPatch, *tasks: Any) -> list[str]:
    asked: list[str] = []

    def ask(_settings: Any, _scope: Any, *, project_id: str, purpose: str, schema: dict[str, Any], prompt: Any) -> Answer:
        assert purpose == "TASK_SUGGESTION" and schema["additionalProperties"] is False and project_id
        asked.append(prompt(6000))
        return Answer({"tasks": list(tasks)}, "small-model", "")

    monkeypatch.setattr(suggestions.local_question, "ask", ask)
    return asked


def at(desk: Desk, end: str) -> str:
    return f"/control/projects/{desk.project_id}/goals/{desk.goal_id}/tasks/{end}"


def stored(desk: Desk) -> int:
    return len(desk.order())


def test_a_proposal_is_shown_and_stores_nothing(desk: Desk, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.add("Already here")
    asked = answers(monkeypatch, proposed("check", "Check the links", "CHECK_LINKS"), proposed("fix", "Fix them", needs=("check", "gone", "fix")))
    before = stored(desk)
    shown = client.post(at(desk, "suggest")).json()
    assert (shown["authority"], shown["model"], shown["dependencies_left_out"]) == ("DRAFT_OF_A_MODEL", "small-model", 2)
    assert [(row["key"], row["work_kind"], row["depends_on"]) for row in shown["tasks"]] == [("check", "CHECK_LINKS", []), ("fix", None, ["check"])]
    assert stored(desk) == before
    question = json.loads(asked[0].split("\n\n", 1)[1])
    assert question["existing_tasks"] == ["Already here"] and question["goal"]["objective"] == desk.goal()["objective"]
    assert set(question["kinds_of_work"]) == {"MANUAL", *discover().kinds}


@pytest.mark.parametrize("tasks", [
    [], [proposed("a", "A", "SHELL")], [proposed("a", "A"), proposed("a", "B")], [proposed("a", "two\nlines")], [proposed("a", " ")],
    [proposed("a", "hidden \u202e text")], [proposed("A b", "A")], [{**proposed("a", "A"), "approved": True}], ["text"],
    [proposed("a", "A", needs=("b",)), proposed("b", "B", needs=("a",))], [proposed(f"t{index}", "T") for index in range(13)]])
def test_an_answer_that_breaks_a_rule_is_refused_whole(desk: Desk, client: TestClient, monkeypatch: pytest.MonkeyPatch, tasks: list[Any]) -> None:
    answers(monkeypatch, *tasks)
    before = stored(desk)
    refused = client.post(at(desk, "suggest"))
    assert (refused.status_code, refused.json()["detail"], stored(desk)) == (409, "LOCAL_MODEL_ANSWER_UNUSABLE", before)


@pytest.mark.parametrize("code", ["LOCAL_MODEL_NOT_READY", "LOCAL_MODEL_TIMEOUT"])
def test_a_model_that_does_not_answer_is_named(desk: Desk, client: TestClient, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    def fail(*_: Any, **__: Any) -> Answer:
        raise QuestionFailed(code)

    monkeypatch.setattr(suggestions.local_question, "ask", fail)
    assert client.post(at(desk, "suggest")).json()["detail"] == code


def test_the_chosen_rows_become_ordinary_drafts_once(desk: Desk, client: TestClient) -> None:
    rows = [{"key": "check", "title": "Check every link", "work_kind": "CHECK_LINKS"},
            {"key": "fix", "title": "Fix them", "description": "By hand", "depends_on": ["check"]}]
    body = {"tasks": rows, "idempotency_key": "web-suggest-1"}
    before = stored(desk)
    first = client.post(at(desk, "save-suggestions"), json=body)
    assert first.status_code == 200, first.text
    assert client.post(at(desk, "save-suggestions"), json=body).status_code == 200 and stored(desk) == before + 2
    found = {item["title"]: item for item in first.json()["tasks"]}
    assert found["Fix them"]["depends_on"] == [found["Check every link"]["id"]]
    assert (found["Check every link"]["state"], found["Fix them"]["state"], found["Fix them"]["work_kind"]) == ("READY", "BLOCKED", None)
    assert first.json()["plans"] == []  # saving proposes no plan and starts nothing


@pytest.mark.parametrize(("rows", "code"), [
    ([{"key": "a", "title": "A", "depends_on": ["b"]}], "SUGGESTION_ROWS_INVALID"), ([{"key": "a", "title": "A"}, {"key": "a", "title": "B"}], "SUGGESTION_ROWS_INVALID"),
    ([{"key": "a", "title": "A"}, {"key": "b", "title": ""}], "TASK_TITLE_INVALID"),
    ([{"key": "a", "title": "A"}, {"key": "b", "title": "B", "work_kind": "SHELL"}], ""),
    ([{"key": "a", "title": "A", "depends_on": ["b"]}, {"key": "b", "title": "B", "depends_on": ["a"]}], "")])
def test_all_rows_are_saved_or_none(desk: Desk, client: TestClient, rows: list[dict[str, Any]], code: str) -> None:
    before = stored(desk)
    refused = client.post(at(desk, "save-suggestions"), json={"tasks": rows, "idempotency_key": "web-suggest-2"})
    assert refused.status_code in (409, 422) and refused.json()["detail"].startswith(code) and stored(desk) == before


def test_a_closed_goal_is_not_asked_about(desk: Desk, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = answers(monkeypatch, proposed("a", "A"))
    goal = f"/control/projects/{desk.project_id}/goals/{desk.goal_id}"
    client.post(f"{goal}/archive", json={"expected_hash": desk.goal()["content_hash"]})
    assert client.post(at(desk, "suggest")).status_code == 409 and asked == []
