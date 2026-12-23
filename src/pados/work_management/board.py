# SPDX-License-Identifier: AGPL-3.0-only
"""The planning page of a project: what the board and the timeline show. PROJECTION ONLY.

The columns of the board are the states the server computes. A card can be moved only where an existing change of the
task leads: a person reports a manual task as finished, or takes that back. Every other move is refused with the reason,
because the state comes from a run, from other tasks or from subtasks. ``moves`` only explains; the change itself goes
through the task report route, which checks it again.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from sqlalchemy.orm import Session

from pados.control.product_projects import project_view
from pados.work_management import goals as goal_service
from pados.work_management.graph import waiting_for, waiting_outside
from pados.work_management.links import link_views
from pados.work_management.planning import list_milestones
from pados.work_management.workset import WorkSet, progress, read_work

STATES: Final = ("READY", "BLOCKED", "RUNNING", "FAILED", "DONE")
GOALS_MAX = 50
_CARD = ("id", "goal_id", "parent_id", "title", "state", "source", "waiting_for", "waiting_outside", "depends_on",
         "work_kind", "revision", "run", "subtasks", "subtasks_done", "start_date", "due_date", "priority",
         "milestone_id", "owner_label")


def _refusal(card: Mapping[str, Any], target: str, held: bool) -> str:
    if card["subtasks"]:
        return "MOVE_COUNTED_FROM_SUBTASKS"
    if target == "RUNNING":
        return "MOVE_RUNNING_NEEDS_AN_APPROVED_PLAN" if card["work_kind"] else "MOVE_PADOS_DOES_NOT_RUN_THIS"
    if target == "FAILED":
        return "MOVE_FAILED_COMES_FROM_A_RUN"
    if target == "BLOCKED":
        return "MOVE_BLOCKED_COMES_FROM_DEPENDENCIES"
    if target == "DONE":
        return "MOVE_DONE_COMES_FROM_A_RUN"
    return "MOVE_WAITS_FOR_OTHER_WORK" if held and card["work_kind"] is None else "MOVE_STATE_COMES_FROM_A_RUN"


def card_moves(card: Mapping[str, Any], held: bool) -> dict[str, dict[str, str | None]]:
    """For each other column: the report that leads there, or why the card can not go there. ``held``: the task still
    waits for other work, so taking its report back leads to BLOCKED, not to READY."""
    manual = card["work_kind"] is None and not card["subtasks"]
    allowed: dict[str, str] = {}
    if manual and card["state"] in {"READY", "BLOCKED"}:
        allowed["DONE"] = "REPORT_DONE"
    if manual and card["state"] == "DONE" and card["source"] == "PERSON":
        allowed["BLOCKED" if held else "READY"] = "WITHDRAW_REPORT"
    return {target: {"action": allowed.get(target), "reason": None if target in allowed else _refusal(card, target, held)}
            for target in STATES if target != card["state"]}


def _cards(work: WorkSet, goal_id: str) -> list[dict[str, Any]]:
    done = {str(row["id"]) for row in work.every_task() if row["state"] == "DONE"}
    return [{**{key: row[key] for key in _CARD}, "moves": card_moves(row, bool(
        waiting_for(work.graph, str(row["id"]), done) or waiting_outside(work.graph, str(row["id"]))))}
            for row in work.tasks[goal_id]]


def _late_against(card: Mapping[str, Any], work: WorkSet, by_id: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The unfinished tasks this one waits for that are due after it, its own and those of the tasks above it."""
    needed = dict.fromkeys(item for owner in (card["id"], *work.graph.ancestors(str(card["id"])))
                           for item in work.graph.depends_on.get(str(owner), ()))
    return [{"code": "DUE_BEFORE_PREREQUISITE", "goal_id": card["goal_id"], "task_id": card["id"], "other": by_id[item]["title"]}
            for item in needed if by_id[item]["state"] != "DONE" and by_id[item]["due_date"] is not None
            and card["due_date"] < by_id[item]["due_date"]]


def _outside_conflicts(work: WorkSet, by_id: Mapping[str, Mapping[str, Any]],
                       views: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The same for links to other goals. A withheld item is named by nothing and its date is not told."""
    shown = {str(view["id"]): view for view in views if view["direction"] == "OUT"}
    found = []
    for link in work.links:
        view = shown.get(link.id)
        if view is None or link.relation != "DEPENDS_ON" or link.target.finished or link.target.due_date is None:
            continue
        task = by_id.get(str(link.source.task_id)) if link.source.task_id else None
        own = task["due_date"] if task else work.schedules[link.source.goal_id]["due_date"]
        if own is not None and own < link.target.due_date and not (task and task["state"] == "DONE"):
            found.append({"code": "DUE_BEFORE_PREREQUISITE", "goal_id": link.source.goal_id,
                          "task_id": link.source.task_id, "other": view["title"]})
    return found


def planning_conflicts(work: WorkSet, milestones: Sequence[Mapping[str, Any]],
                       views: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Dates that can not all be kept. Finished tasks have none."""
    by_id = {str(row["id"]): row for row in work.every_task()}
    stones = {str(row["id"]): row for row in milestones}
    found: list[dict[str, Any]] = []
    for card in by_id.values():
        if card["due_date"] is None or card["state"] == "DONE":
            continue
        found += _late_against(card, work, by_id)
        place = {"goal_id": card["goal_id"], "task_id": card["id"]}
        stone, goal_due = stones.get(str(card["milestone_id"])), work.schedules[str(card["goal_id"])]["due_date"]
        if stone and stone["due_date"] is not None and card["due_date"] > stone["due_date"]:
            found.append({"code": "DUE_AFTER_MILESTONE", **place, "other": stone["title"]})
        if goal_due is not None and card["due_date"] > goal_due:
            found.append({"code": "DUE_AFTER_GOAL", **place, "other": None})
    return found + _outside_conflicts(work, by_id, views)


def planning_page(session: Session, project_id: str) -> dict[str, Any]:
    project = project_view(session, project_id)
    found = goal_service.list_goals(session, project_id)
    open_goals = [goal for goal in found if not goal.closed]
    work = read_work(session, open_goals[:GOALS_MAX])
    milestones = list_milestones(session, project_id)
    views = link_views(work.links, {goal.root_id for goal in work.goals})
    entries = [{"id": goal.root_id, "objective": goal.current["objective"], "status": goal.current["status"],
                **work.schedules[goal.root_id], "progress": progress(work.tasks[goal.root_id]),
                "tasks": _cards(work, goal.root_id)}
               for goal in work.goals]
    return {"projection": "pados.work.planning.v1", "authority": "PROJECTION_ONLY", "project": project,
            "states": list(STATES), "goals": entries, "milestones": milestones, "links": views,
            "conflicts": planning_conflicts(work, milestones, views), "closed_goals": len(found) - len(open_goals),
            "truncated": len(open_goals) > GOALS_MAX}
