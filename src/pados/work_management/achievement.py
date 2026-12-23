# SPDX-License-Identifier: AGPL-3.0-only
"""A person says that a goal is achieved. ``progress`` is what they see before; it never decides.

Tasks count when their state is DONE (``states``); a result counts only with its recorded step-up decision. If work is
still open the person must say that they saw it. The numbers of that moment go into the goal's history.

The states are those of P6.11: only an ACTIVE goal becomes ACHIEVED or PARTIALLY_ACHIEVED, and a project has one ACTIVE
goal. A confirmed goal that never got that place takes it for this one transaction: the goal that holds it waits
(ACTIVE, WAITING_HUMAN) and gets it back (ACTIVE) before the commit, so no other session ever sees it move.

``project_goal.service.ProjectControllerService.run_cycle`` is not used here or by the step driver. It steers its own
``project_tasks`` graph, which no product flow fills, and would decide an achievement by itself.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pados.project_goal import repository
from pados.project_goal.engine import assert_goal_transition
from pados.project_goal.schemas import GoalStatus
from pados.project_goal.service import ProjectGoalService
from pados.work_management import tasks
from pados.work_management.common import (
    GOVERNED,
    GoalLineage,
    WorkRefused,
    clean_text,
    load_goal,
    record,
    rows,
)
from pados.work_management.plan_records import close_plan, goal_plans, has_open_run
from pados.work_management.states import run_marks, task_states


class GoalAchieve(BaseModel):
    expected_hash: str = Field(min_length=64, max_length=64)
    outcome: Literal["ACHIEVED", "PARTIALLY_ACHIEVED"]
    note: str = Field(default="", max_length=10_000)
    open_work_seen: bool = False  # the person was shown what is not finished


def progress(shown: Sequence[Mapping[str, Any]], plans: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Counted over the tasks without subtasks; ``shown`` has the computed states."""
    leaves = [str(row["state"]) for row in shown if not row["subtasks"]]
    results = [plan["result"] for plan in plans]
    return {"tasks": len(leaves), "tasks_done": leaves.count("DONE"), "tasks_failed": leaves.count("FAILED"),
            "results_accepted": results.count("ACCEPTED"), "results_waiting": results.count("WAITING"),
            "runs_open": sum(has_open_run(dict(plan)) for plan in plans)}


def _now(session: Session, goal: GoalLineage, plans: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    active = tasks.load_tasks(session, goal)
    graph = tasks.build_graph(active, tasks.load_dependencies(session, goal))
    states = task_states(active, graph, run_marks(active, plans))
    return progress([states[item] for item in graph.tree_order()], plans)


def _close_plans(session: Session, goal: GoalLineage, plans: Sequence[dict[str, Any]]) -> None:
    for plan in plans:
        if plan["status"] in {"ACTIVE", "AT_RISK"}:
            close_plan(session, goal, plan, "COMPLETED" if plan["loop_status"] == "COMPLETED" else "SUPERSEDED")
        elif plan["status"] in {"DRAFT", "PENDING_APPROVAL", "APPROVED"}:
            close_plan(session, goal, plan, "CANCELLED")


def _move(session: Session, goal_id: str, before: GoalStatus, after: GoalStatus) -> None:
    assert_goal_transition(before, after)
    repository.transition(session, "project_goals", goal_id, before.value, after.value)


def _finish(session: Session, goal: GoalLineage, version_id: str, status: GoalStatus, outcome: GoalStatus) -> None:
    rows(session, "SELECT id FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": goal.project_id})
    holder: str | None = None
    if status is not GoalStatus.ACTIVE:
        busy = rows(session, "SELECT id::text AS id FROM project_goals WHERE project_id = CAST(:id AS uuid) "
                             "AND status = 'ACTIVE' FOR UPDATE", {"id": goal.project_id})
        holder = str(busy[0]["id"]) if busy else None
        if holder:
            _move(session, holder, GoalStatus.ACTIVE, GoalStatus.WAITING_HUMAN)
        if status is GoalStatus.APPROVED:
            ProjectGoalService().activate(session, version_id, project_id=goal.project_id,
                                          idempotency_key=f"goal-active:{version_id}")
        else:
            _move(session, version_id, status, GoalStatus.ACTIVE)
    _move(session, version_id, GoalStatus.ACTIVE, outcome)
    if holder:
        _move(session, holder, GoalStatus.WAITING_HUMAN, GoalStatus.ACTIVE)


def achieve_goal(session: Session, project_id: str, goal_id: str, payload: GoalAchieve) -> GoalLineage:
    goal = load_goal(session, project_id, goal_id, lock=True)
    current, outcome = goal.current, GoalStatus(payload.outcome)
    if current["content_hash"] != payload.expected_hash:
        raise WorkRefused("GOAL_CHANGED_SINCE_READ")
    if current["status"] == outcome.value:
        return goal
    if current["status"] not in GOVERNED:
        raise WorkRefused("GOAL_IS_CLOSED" if goal.closed else "GOAL_NOT_CONFIRMED")
    note = clean_text(payload.note, limit=1000, code="WORK_TEXT_INVALID", lines=True)
    plans = goal_plans(session, goal)
    seen = _now(session, goal, plans)
    if seen["runs_open"]:
        raise WorkRefused("GOAL_HAS_ACTIVE_RUN")
    unfinished = seen["tasks_done"] < seen["tasks"] or seen["results_waiting"] > 0
    if unfinished and not payload.open_work_seen:
        raise WorkRefused("GOAL_HAS_OPEN_WORK")
    _close_plans(session, goal, plans)
    _finish(session, goal, str(current["id"]), GoalStatus(str(current["status"])), outcome)
    record(session, goal, f"PROJECT_GOAL_{outcome.value}",
           {"version": goal.number_of(str(current["id"])), "note": note, "progress": seen, "decided_by": "PERSON"},
           f"goal-achieved:{current['id']}")
    return load_goal(session, project_id, goal_id)
