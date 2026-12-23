# SPDX-License-Identifier: AGPL-3.0-only
"""The goals of one or many projects with their tasks, states and links, read together with a fixed number of queries
(plus one per project for its goals), so that every page works from the same calculation."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from pados.work_management.common import GoalLineage
from pados.work_management.graph import TaskGraph
from pados.work_management.links import Link, load_links, outside_waits
from pados.work_management.plan_records import plans_of
from pados.work_management.planning import schedules
from pados.work_management.states import run_marks, task_states
from pados.work_management.task_records import build_graph, dependencies_of, tasks_of


@dataclass(frozen=True)
class WorkSet:
    goals: tuple[GoalLineage, ...]
    graph: TaskGraph
    tasks: dict[str, tuple[dict[str, Any], ...]]  # by goal, in tree order, each with the state the server computed
    schedules: dict[str, dict[str, Any]]
    links: tuple[Link, ...]

    def every_task(self) -> list[dict[str, Any]]:
        return [row for goal in self.goals for row in self.tasks[goal.root_id]]


def read_work(session: Session, goals: Sequence[GoalLineage]) -> WorkSet:
    roots = [goal.root_id for goal in goals]
    active = tasks_of(session, roots)
    links = load_links(session, goals)
    graph = build_graph(active, dependencies_of(session, roots), outside_waits(links, active))
    plans = plans_of(session, [str(row["id"]) for goal in goals for row in goal.versions])
    states = task_states(active, graph, run_marks(active, plans))
    by_id = {str(row["id"]): row for row in active}
    placed: dict[str, list[dict[str, Any]]] = {root: [] for root in roots}
    for item in graph.tree_order():
        row = by_id[item]
        placed[str(row["goal_id"])].append({**row, **states[item], "depends_on": list(graph.depends_on.get(item, ()))})
    return WorkSet(goals=tuple(goals), graph=graph, tasks={root: tuple(found) for root, found in placed.items()},
                   schedules=schedules(session, roots), links=tuple(links))


def progress(tasks: Sequence[dict[str, Any]]) -> dict[str, int]:
    """Only tasks without subtasks count, so that no work is counted twice."""
    leaves = [row for row in tasks if row["subtasks"] == 0]
    return {"done": sum(row["state"] == "DONE" for row in leaves), "total": len(leaves)}
