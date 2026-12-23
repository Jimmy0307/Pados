# SPDX-License-Identifier: AGPL-3.0-only
"""The fixed rules of the planning pages: waits for other goals, suggested order, overdue, and cells of a spreadsheet."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from pados.work_management.graph import Node, TaskGraph
from pados.work_management.planning import overdue
from pados.work_management.search import patterns_of, words_of
from pados.work_management.states import task_states
from pados.work_management.today import suggest
from pados.work_management.transfer import csv_cell
from tests.work_management.test_states import task

TODAY = date(2026, 12, 24)


def held(tasks: list[dict[str, Any]], outside: dict[str, tuple[str, ...]],
         edges: list[tuple[str, str]] | None = None) -> dict[str, dict[str, Any]]:
    nodes = (Node(row["id"], row["parent_id"], index) for index, row in enumerate(tasks))
    return task_states(tasks, TaskGraph.build(nodes, edges or [], outside), {})


def test_a_wait_for_another_goal_blocks_like_a_dependency_and_holds_the_subtasks() -> None:
    found = held([task("p"), task("c", "p"), task("other")], {"p": ("link",)})
    assert (found["c"]["state"], found["c"]["waiting_outside"]) == ("BLOCKED", ["link"])
    assert found["p"]["state"] == "BLOCKED" and found["other"]["state"] == "READY"


def test_a_finished_task_does_not_wait() -> None:
    found = held([task("a", reported_done_at="2026-12-24")], {"a": ("link",)})
    assert (found["a"]["state"], found["a"]["waiting_outside"]) == ("DONE", [])


def open_task(name: str, **change: Any) -> dict[str, Any]:
    return {"id": name, "title": name, "state": "READY", "subtasks": 0, "due_date": None, "priority": "NORMAL",
            "owner_label": "", "work_kind": None, "project_id": "p", "project_name": "P", "goal_id": "g",
            "goal_objective": "G", **change}


def test_the_suggested_order_follows_its_rules_and_says_them() -> None:
    tasks = [open_task("plain"), open_task("unlocks"), open_task("urgent", priority="URGENT"), open_task("high", priority="HIGH"),
             open_task("soon", due_date=TODAY + timedelta(days=6)), open_task("late", due_date=TODAY - timedelta(days=1)),
             open_task("very late", due_date=TODAY - timedelta(days=9), state="FAILED"),
             open_task("next week", due_date=TODAY + timedelta(days=7)),
             open_task("waits", state="BLOCKED", due_date=TODAY), open_task("parent", subtasks=2, due_date=TODAY)]
    found = suggest(tasks, {"unlocks": 2}, TODAY)
    assert [item["title"] for item in found] == ["very late", "late", "soon", "urgent", "high", "unlocks", "next week", "plain"]
    assert [reason["code"] for reason in found[0]["reasons"]] == ["OVERDUE", "FAILED_BEFORE"]
    assert found[0]["reasons"][0]["days"] == 9 and found[-1]["reasons"] == [{"code": "READY"}]
    assert found == suggest(tasks, {"unlocks": 2}, TODAY)


def test_overdue_is_after_the_day_and_never_for_finished_work() -> None:
    assert overdue(TODAY - timedelta(days=1), "READY", TODAY) and not overdue(TODAY, "READY", TODAY)
    assert not overdue(TODAY - timedelta(days=1), "DONE", TODAY) and not overdue(None, "READY", TODAY)


@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", " =1", "＝1+1", "　＝1"])
def test_a_cell_that_would_run_is_shown_as_text(value: str) -> None:
    assert csv_cell(value) == f"'{value}"


def test_other_cells_stay_as_they_are() -> None:
    assert [csv_cell(value) for value in (None, 3, TODAY, "整理 =1", "")] == ["", "3", "2026-12-24", "整理 =1", ""]


def test_search_words_are_literal() -> None:
    assert patterns_of(words_of(" 列印　100%  a_b ")) == ["%列印%", r"%100\%%", r"%a\_b%"]


def test_a_search_keeps_the_full_width_characters_of_a_name() -> None:
    """The stored names are not changed, so a query that is would never find 「手冊（第二版）」."""
    from pados.work_management.search import words_of

    assert words_of("　手冊（第二版）　ＡＢＣ ") == ["手冊（第二版）", "ＡＢＣ"]
