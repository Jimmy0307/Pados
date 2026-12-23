# SPDX-License-Identifier: AGPL-3.0-only
"""Task states come from the run, the dependencies or a person's report; never from the task's own text."""
from __future__ import annotations

from typing import Any

from pados.work_management.graph import Node, TaskGraph
from pados.work_management.states import run_marks, task_states, text_hash


def task(name: str, parent: str | None = None, **change: Any) -> dict[str, Any]:
    return {"id": name, "parent_id": parent, "title": name, "description": "", "acceptance_criteria": [],
            "work_kind": "CHECK_LINKS", "position": 0, "reported_done_at": None, **change}


def plan(tasks: list[dict[str, Any]], steps: dict[int, str], loop: str = "RUNNING", **change: Any) -> dict[str, Any]:
    return {"id": "plan", "loop_id": "loop", "loop_status": loop, "result": None, "steps_state": steps,
            "task_graph": {"steps": [{"task_id": row["id"], "sequence": index, "text_hash": text_hash(row)}
                                     for index, row in enumerate(tasks, 1)]}, **change}


def states(tasks: list[dict[str, Any]], edges: list[tuple[str, str]] | None = None,
           plans: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    graph = TaskGraph.build((Node(row["id"], row["parent_id"], index) for index, row in enumerate(tasks)), edges or [])
    return task_states(tasks, graph, run_marks(tasks, plans or []))


def test_without_a_run_the_dependencies_decide() -> None:
    found = states([task("a"), task("b")], [("b", "a")])
    assert (found["a"]["state"], found["a"]["source"]) == ("READY", "DEPENDENCIES")
    assert (found["b"]["state"], found["b"]["waiting_for"]) == ("BLOCKED", ["a"])


def test_a_passed_step_is_done_from_execution_and_unblocks_the_next() -> None:
    tasks = [task("a"), task("b")]
    found = states(tasks, [("b", "a")], [plan(tasks[:1], {1: "PASSED"}, "COMPLETED")])
    assert (found["a"]["state"], found["a"]["source"]) == ("DONE", "EXECUTION")
    assert found["a"]["run"]["loop_id"] == "loop" and found["a"]["run"]["result"] is None
    assert found["b"]["state"] == "READY"


def test_an_edit_after_the_run_opens_the_task_again() -> None:
    tasks = [task("a")]
    ran = plan(tasks, {1: "PASSED"}, "COMPLETED")
    found = states([{**tasks[0], "title": "changed"}], [], [ran])
    assert found["a"]["state"] == "READY" and found["a"]["run"]["changed_after_run"] is True


def test_a_step_that_did_not_pass_and_a_step_never_reached() -> None:
    tasks = [task("a"), task("b"), task("c")]
    stopped = plan(tasks, {1: "PASSED", 2: "FAILED", 3: "PENDING"}, "FAILED_RECOVERABLE")
    found = states(tasks, [("c", "b")], [stopped])
    assert [found[name]["state"] for name in "abc"] == ["DONE", "FAILED", "RUNNING"]
    ended = plan(tasks, {1: "PASSED", 2: "FAILED", 3: "PENDING"}, "CANCELLED")
    assert states(tasks, [("c", "b")], [ended])["c"]["state"] == "BLOCKED"


def test_a_person_can_report_a_manual_task_and_the_source_says_so() -> None:
    found = states([task("a", work_kind=None, reported_done_at="2026-12-23")])
    assert (found["a"]["state"], found["a"]["source"]) == ("DONE", "PERSON")


def test_a_parent_is_counted_from_its_subtasks() -> None:
    tasks = [task("p"), task("p1", "p"), task("p2", "p"), task("q")]
    found = states(tasks, [("q", "p")], [plan([tasks[1]], {1: "PASSED"}, "COMPLETED")])
    assert (found["p"]["state"], found["p"]["source"], found["p"]["subtasks_done"]) == ("READY", "SUBTASKS", 1)
    assert found["q"]["waiting_for"] == ["p"]
    done = states(tasks, [("q", "p")], [plan(tasks[1:3], {1: "PASSED", 2: "PASSED"}, "COMPLETED")])
    assert done["p"]["state"] == "DONE" and done["q"]["state"] == "READY"


def test_the_newest_run_counts() -> None:
    tasks = [task("a")]
    newer = plan(tasks, {1: "FAILED"}, "FAILED_TERMINAL", id="new")
    older = plan(tasks, {1: "PASSED"}, "COMPLETED", id="old")
    assert states(tasks, [], [newer, older])["a"]["state"] == "FAILED"
