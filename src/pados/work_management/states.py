# SPDX-License-Identifier: AGPL-3.0-only
"""The state of every task, worked out by the server on each read and stored nowhere.

======== =============================================================================
state    where it comes from (``source``)
======== =============================================================================
RUNNING  EXECUTION: its step is in a run that is not finished
DONE     EXECUTION: its step passed and, for a check, found nothing wrong; or
         PERSON: a manual task a person reported finished
FAILED   EXECUTION: its step did not pass, or its check ran and found a problem
BLOCKED  DEPENDENCIES: an unfinished task it waits for (``waiting_for`` names them)
READY    DEPENDENCIES: nothing holds it back
======== =============================================================================

A parent has no state of its own: it is counted from its subtasks (SUBTASKS). ``DONE`` is not acceptance; ``result``
says what happened to the result of the run (none, waiting, ACCEPTED, REJECTED), and only the recorded step-up
decision makes it ACCEPTED. A task whose text changed after its run is open again (``changed_after_run``).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pados.project_goal.repository import stable_hash
from pados.work_management.graph import TaskGraph, waiting_for
from pados.work_management.plan_records import UNRESOLVED, has_open_run

_TEXT = ("title", "description", "acceptance_criteria", "work_kind")


def text_hash(task: Mapping[str, Any]) -> str:
    inputs = {"work_inputs": task["work_inputs"]} if task.get("work_inputs") else {}
    return stable_hash({**{key: task[key] for key in _TEXT}, **inputs})


@dataclass(frozen=True)
class RunMark:
    """What the newest run that contained a task says about it."""

    state: str
    plan_id: str
    loop_id: str
    step_sequence: int
    step_status: str
    loop_status: str
    result: str | None
    changed_after_run: bool

    def view(self) -> dict[str, Any]:
        return {"plan_id": self.plan_id, "loop_id": self.loop_id, "step_sequence": self.step_sequence,
                "step_status": self.step_status, "loop_status": self.loop_status, "result": self.result,
                "changed_after_run": self.changed_after_run}


def _mark(task: Mapping[str, Any], plan: Mapping[str, Any], step: Mapping[str, Any]) -> RunMark:
    status = str(plan["steps_state"].get(int(step["sequence"]), "PENDING"))
    if status == "PASSED":
        state = "DONE"
    elif has_open_run(dict(plan)) and status not in {"FAILED", "BLOCKED", "TIMED_OUT", "CANCELLED", UNRESOLVED}:
        state = "RUNNING"
    elif status in {"PENDING", "READY"}:
        state = "OPEN"  # the run ended before this step was reached
    else:
        state = "FAILED"
    return RunMark(state=state, plan_id=str(plan["id"]), loop_id=str(plan["loop_id"]),
                   step_sequence=int(step["sequence"]), step_status=status, loop_status=str(plan["loop_status"]),
                   result=plan["result"], changed_after_run=step["text_hash"] != text_hash(task))


def run_marks(tasks: Sequence[Mapping[str, Any]], plans: Sequence[Mapping[str, Any]]) -> dict[str, RunMark]:
    """The newest run of each task (``plans`` is newest first)."""
    by_id = {str(task["id"]): task for task in tasks}
    marks: dict[str, RunMark] = {}
    for plan in plans:
        if not plan["loop_id"]:
            continue
        for step in plan["task_graph"]["steps"]:
            task = by_id.get(str(step["task_id"]))
            if task is not None and str(task["id"]) not in marks:
                marks[str(task["id"])] = _mark(task, plan, step)
    return marks


def _leaf(task: Mapping[str, Any], mark: RunMark | None) -> tuple[str, str]:
    if mark is not None and mark.state == "RUNNING":
        return "RUNNING", "EXECUTION"
    if mark is not None and not mark.changed_after_run and mark.state in {"DONE", "FAILED"}:
        return mark.state, "EXECUTION"
    if task["reported_done_at"] is not None:
        return "DONE", "PERSON"
    return "OPEN", "DEPENDENCIES"


def _parent(states: Sequence[str]) -> str:
    if all(state == "DONE" for state in states):
        return "DONE"
    for state in ("FAILED", "RUNNING", "READY"):
        if state in states:
            return state
    return "BLOCKED"


def task_states(tasks: Sequence[Mapping[str, Any]], graph: TaskGraph,
                marks: Mapping[str, RunMark]) -> dict[str, dict[str, Any]]:
    children = graph.children()
    order = graph.tree_order()
    by_id = {str(task["id"]): task for task in tasks}
    first = {item: _leaf(by_id[item], marks.get(item)) for item in order if not children.get(item)}
    done = {item for item, (state, _) in first.items() if state == "DONE"}
    for item in reversed(order):  # children come before their parent
        if children.get(item) and all(child in done for child in children[item]):
            done.add(item)
    result: dict[str, dict[str, Any]] = {}
    for item in reversed(order):
        waits = waiting_for(graph, item, done)
        if children.get(item):
            state = _parent([str(result[child]["state"]) for child in children[item]])
            source = "SUBTASKS"
        else:
            state, source = first[item]
            if state == "OPEN":
                state = "BLOCKED" if waits else "READY"
        mark = marks.get(item)
        result[item] = {"state": state, "source": source, "waiting_for": waits if state == "BLOCKED" else [],
                        "subtasks_done": sum(child in done for child in children.get(item, [])),
                        "subtasks": len(children.get(item, [])), "run": mark.view() if mark else None}
    return result
