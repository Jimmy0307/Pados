# SPDX-License-Identifier: AGPL-3.0-only
"""Links between goals, or tasks, of different goals and projects (``project_item_links``).

``DEPENDS_ON``  the first item waits for the second. It only adds to what the existing readiness calculation
                (``graph.waiting_for`` and ``states``) already looks at; no state is stored or set here.
``RELATED_TO``  for the person only; it changes nothing.

Classification: an item of a project with a higher level than the project that is being looked at is shown without its
name, project, date or id (``withheld``). Only whether it is finished is told, because the waiting depends on that.

Locks: both goals first (in id order), then one lock for all links. A change inside one goal takes the second lock too
when that goal both waits for others and is waited for, so no two changes can close a circle between them.
"""
from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import require_uuid
from pados.enterprise.classification import DataClassification
from pados.work_management.common import ARCHIVED_PROJECT, GoalLineage, WorkRefused, load_goal, record, require_open, rows
from pados.work_management.graph import Node, TaskGraph, find_cycle
from pados.work_management.plan_records import plans_of
from pados.work_management.states import finished_tasks, run_marks
from pados.work_management.task_records import build_graph, dependencies_of, tasks_of

LINKS_MAX = 100
WITHHELD = "•••"
_LOCK = int.from_bytes(hashlib.sha256(b"pados.item-links").digest()[:8], "big", signed=True)
_COLUMNS = ("id::text AS id, relation, from_project_id::text AS from_project_id, from_goal_id::text AS from_goal_id, "
            "from_task_id::text AS from_task_id, to_project_id::text AS to_project_id, to_goal_id::text AS to_goal_id, "
            "to_task_id::text AS to_task_id")


class LinkAdd(BaseModel):
    """From the goal in the path (or one of its tasks) to a goal, or a task, of another goal."""

    relation: Literal["DEPENDS_ON", "RELATED_TO"]
    task_id: str | None = None
    to_project_id: str
    to_goal_id: str
    to_task_id: str | None = None


class LinkRemove(BaseModel):
    link_id: str = Field(max_length=64)


@dataclass(frozen=True)
class End:
    """One side of a link as it is now."""

    project_id: str
    project_name: str
    level: DataClassification
    goal_id: str
    task_id: str | None
    title: str
    due_date: date | None
    finished: bool
    gone: bool  # archived (or its project is) or withdrawn: a wait for it does not end by itself


@dataclass(frozen=True)
class Link:
    id: str
    relation: str
    source: End
    target: End


def _rows_of(session: Session, goal_ids: Sequence[str]) -> list[dict[str, Any]]:
    return rows(session, f"SELECT {_COLUMNS} FROM project_item_links WHERE from_goal_id = ANY(CAST(:ids AS uuid[])) "
                "OR to_goal_id = ANY(CAST(:ids AS uuid[])) ORDER BY created_at, id",
                {"ids": list(goal_ids)}) if goal_ids else []


def level_of(value: object) -> DataClassification:
    """An unknown level is the strictest one, as for project knowledge."""
    try:
        return DataClassification(str(value or "").strip().upper())
    except ValueError:
        return DataClassification.RESTRICTED


class _Ends:
    """Looks up both sides of many links with one read of each kind."""

    def __init__(self, session: Session, found: Sequence[Mapping[str, Any]], known: Mapping[str, GoalLineage]) -> None:
        wanted = {str(row[f"{side}_goal_id"]): str(row[f"{side}_project_id"]) for row in found for side in ("from", "to")}
        self.goals = {goal_id: known.get(goal_id) or load_goal(session, project_id, goal_id)
                      for goal_id, project_id in wanted.items()}
        self.tasks = {str(row["id"]): row for row in tasks_of(session, list(wanted), archived=True)}
        active = [row for row in self.tasks.values() if row["archived_at"] is None]
        versions = [str(row["id"]) for goal in self.goals.values() for row in goal.versions]
        self.finished = finished_tasks(active, build_graph(active, dependencies_of(session, list(wanted))),
                                       run_marks(active, plans_of(session, versions)))
        self.finished |= finished_goals(self.goals.values(), active, self.finished)
        self.projects = {str(row["id"]): row for row in rows(
            session, "SELECT id::text AS id, name, classification, status FROM projects WHERE id = ANY(CAST(:ids AS uuid[]))",
            {"ids": sorted(set(wanted.values()))})}
        self.due = {str(row["id"]): row["due_date"] for row in rows(
            session, "SELECT project_goal_id::text AS id, due_date FROM project_goal_schedules "
                     "WHERE project_goal_id = ANY(CAST(:ids AS uuid[]))", {"ids": list(wanted)})}

    def end(self, row: Mapping[str, Any], side: str) -> End:
        goal_id, task_id = str(row[f"{side}_goal_id"]), row[f"{side}_task_id"]
        project = self.projects[str(row[f"{side}_project_id"])]
        goal, task = self.goals[goal_id], self.tasks[str(task_id)] if task_id else None
        withdrawn = project["status"] == ARCHIVED_PROJECT or (goal.closed and goal_id not in self.finished)
        return End(project_id=str(project["id"]), project_name=str(project["name"]),
                   level=level_of(project["classification"]), goal_id=goal_id,
                   task_id=str(task_id) if task_id else None,
                   title=str(task["title"] if task else goal.current["objective"]),
                   due_date=task["due_date"] if task else self.due.get(goal_id),
                   finished=str(task_id or goal_id) in self.finished,
                   gone=withdrawn or bool(task and task["archived_at"] is not None))


def finished_goals(goals: Collection[GoalLineage], tasks: Sequence[Mapping[str, Any]], done: Collection[str]) -> set[str]:
    """A goal is finished when it was achieved, or when it has tasks and all of them are done."""
    by_goal: dict[str, list[str]] = {}
    for row in tasks:
        by_goal.setdefault(str(row["goal_id"]), []).append(str(row["id"]))
    return {goal.root_id for goal in goals if goal.current["status"] == "ACHIEVED"
            or (not goal.closed and by_goal.get(goal.root_id) and all(item in done for item in by_goal[goal.root_id]))}


def load_links(session: Session, goals: Sequence[GoalLineage]) -> list[Link]:
    """Every link that touches one of these goals."""
    known = {goal.root_id: goal for goal in goals}
    found = _rows_of(session, list(known))
    if not found:
        return []
    ends = _Ends(session, found, known)
    return [Link(id=str(row["id"]), relation=str(row["relation"]), source=ends.end(row, "from"),
                 target=ends.end(row, "to")) for row in found]


def outside_waits(links: Sequence[Link], tasks: Sequence[Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    """For the readiness calculation: the unfinished links each task waits for. A goal's own link holds all its tasks."""
    held: dict[str, tuple[str, ...]] = {}
    for link in links:
        if link.relation != "DEPENDS_ON" or link.target.finished:
            continue
        owners = [link.source.task_id] if link.source.task_id else [
            str(row["id"]) for row in tasks if row["parent_id"] is None and row["goal_id"] == link.source.goal_id]
        for owner in owners:
            held[owner] = (*held.get(owner, ()), link.id)
    return held


def _side_view(link: Link, own: End, other: End, direction: str) -> dict[str, Any]:
    base = {"id": link.id, "relation": link.relation, "direction": direction, "own_goal_id": own.goal_id,
            "own_task_id": own.task_id, "finished": other.finished, "gone": other.gone}
    if not own.level.permits(other.level):
        return {**base, "withheld": True, "project_id": None, "project_name": None, "goal_id": None, "task_id": None,
                "title": None, "due_date": None}
    return {**base, "withheld": False, "project_id": other.project_id, "project_name": other.project_name,
            "goal_id": other.goal_id, "task_id": other.task_id, "title": other.title, "due_date": other.due_date}


def link_views(links: Sequence[Link], goal_ids: Collection[str]) -> list[dict[str, Any]]:
    """Each link from the side of these goals: ``OUT`` when the own item waits, ``IN`` when it is waited for."""
    shown = [_side_view(link, link.source, link.target, "OUT") for link in links if link.source.goal_id in goal_ids]
    return shown + [_side_view(link, link.target, link.source, "IN") for link in links if link.target.goal_id in goal_ids]


# --- circles over several goals ---------------------------------------------------------------------------------------
_NEAR = """
    WITH RECURSIVE near AS (
      SELECT CAST(:goal AS uuid) AS id
      UNION SELECT CASE WHEN l.from_goal_id = n.id THEN l.to_goal_id ELSE l.from_goal_id END
      FROM project_item_links l JOIN near n ON n.id IN (l.from_goal_id, l.to_goal_id) WHERE l.relation = 'DEPENDS_ON')
    SELECT id::text AS id FROM near"""


def refuse_cross_cycle(session: Session, goal: GoalLineage, tasks: Sequence[Mapping[str, Any]],
                       edges: Sequence[tuple[str, str]], extra: tuple[str, str] | None = None) -> None:
    """Refuse a change of ``goal`` that makes goals wait for each other. ``extra`` is a new wait for another goal."""
    touching = [row for row in _rows_of(session, [goal.root_id]) if row["relation"] == "DEPENDS_ON"]
    if extra is None and not ({row["from_goal_id"] == goal.root_id for row in touching} == {True, False}):
        return
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})
    near = {str(row["id"]) for row in rows(session, _NEAR, {"goal": goal.root_id})}
    if extra is not None:
        far = _goal_of(session, extra[1])
        near |= {str(row["id"]) for row in rows(session, _NEAR, {"goal": far})}
    others = sorted(near - {goal.root_id})
    everything = [*({**row, "goal_id": goal.root_id} for row in tasks), *tasks_of(session, others)]
    waits = [(str(row["from_task_id"] or row["from_goal_id"]), str(row["to_task_id"] or row["to_goal_id"]))
             for row in _rows_of(session, sorted(near)) if row["relation"] == "DEPENDS_ON"]
    nodes = [Node(goal_id, None, 0) for goal_id in sorted(near)]
    nodes += [Node(str(row["id"]), row["parent_id"] or str(row["goal_id"]), int(row["position"])) for row in everything]
    cycle = find_cycle(TaskGraph.build(nodes, [*edges, *dependencies_of(session, others), *waits,
                                               *([extra] if extra else [])]))
    if cycle:
        raise WorkRefused("TASK_DEPENDENCY_CYCLE", detail=_cycle_names(session, goal, everything, cycle))


def _goal_of(session: Session, item_id: str) -> str:
    """The goal of a task; a goal is its own."""
    return str(session.execute(text("SELECT COALESCE((SELECT project_goal_id FROM project_task_drafts "
                                    "WHERE id = CAST(:id AS uuid)), CAST(:id AS uuid))::text"), {"id": item_id}).scalar_one())


def _cycle_names(session: Session, goal: GoalLineage, tasks: Sequence[Mapping[str, Any]], cycle: list[str]) -> str:
    """The names of the circle; those of projects with a higher level are withheld."""
    found = rows(session, """
        SELECT g.id::text AS id, g.objective, p.classification FROM project_goals g JOIN projects p ON p.id = g.project_id
        WHERE g.id = ANY(CAST(:ids AS uuid[]))""", {"ids": sorted({str(row["goal_id"]) for row in tasks} | {goal.root_id})})
    levels = {str(row["id"]): level_of(row["classification"]) for row in found}
    names = {str(row["id"]): (str(row["id"]), str(row["objective"])) for row in found}
    names |= {str(row["id"]): (str(row["goal_id"]), str(row["title"])) for row in tasks}
    own = levels[goal.root_id]
    shown = [names[item][1] if own.permits(levels[names[item][0]]) else WITHHELD for item in cycle[:8] if item in names]
    return " → ".join([*shown, shown[0]]) if shown else WITHHELD


def waiting_from_outside(session: Session, goal: GoalLineage, task_ids: Collection[str]) -> list[str]:
    """The names of live items of other goals that wait for one of these tasks."""
    return [link.source.title if link.target.level.permits(link.source.level) else WITHHELD
            for link in load_links(session, [goal])
            if link.relation == "DEPENDS_ON" and link.target.task_id in task_ids and not link.source.gone]


# --- changes ----------------------------------------------------------------------------------------------------------
def _live_task(session: Session, goal: GoalLineage, task_id: str | None) -> str | None:
    if task_id is None:
        return None
    wanted = require_uuid(task_id)
    if all(row["id"] != wanted for row in tasks_of(session, [goal.root_id])):
        raise WorkRefused("TASK_NOT_FOUND", 404)
    return wanted


def _lock_both(session: Session, own: tuple[str, str], other: tuple[str, str]) -> tuple[GoalLineage, GoalLineage]:
    first, second = load_goal(session, *own), load_goal(session, *other)
    if first.root_id == second.root_id:
        raise WorkRefused("LINK_NEEDS_ANOTHER_GOAL", 422)
    locked = {goal.root_id: load_goal(session, goal.project_id, goal.root_id, lock=True)
              for goal in sorted((first, second), key=lambda goal: goal.root_id)}
    for goal in locked.values():
        require_open(goal)
    return locked[first.root_id], locked[second.root_id]


def add_link(session: Session, project_id: str, goal_id: str, payload: LinkAdd) -> None:
    source, target = _lock_both(session, (project_id, goal_id), (payload.to_project_id, payload.to_goal_id))
    task, needed = _live_task(session, source, payload.task_id), _live_task(session, target, payload.to_task_id)
    values = {"relation": payload.relation, "fp": source.project_id, "fg": source.root_id, "ft": task,
              "tp": target.project_id, "tg": target.root_id, "tt": needed}
    ends = ("from_goal_id", "from_task_id", "to_goal_id", "to_task_id")
    existing = _rows_of(session, [source.root_id])
    if any(row["relation"] == payload.relation and tuple(row[end] for end in ends)
           == (source.root_id, task, target.root_id, needed) for row in existing):
        return
    if max(len(existing), len(_rows_of(session, [target.root_id]))) >= LINKS_MAX:
        raise WorkRefused("LINK_LIMIT_REACHED", detail=str(LINKS_MAX))
    if payload.relation == "DEPENDS_ON":
        refuse_cross_cycle(session, source, tasks_of(session, [source.root_id]),
                           dependencies_of(session, [source.root_id]), (task or source.root_id, needed or target.root_id))
    made = rows(session, """
        INSERT INTO project_item_links(relation, from_project_id, from_goal_id, from_task_id, to_project_id, to_goal_id,
          to_task_id) VALUES (:relation, CAST(:fp AS uuid), CAST(:fg AS uuid), CAST(:ft AS uuid), CAST(:tp AS uuid),
          CAST(:tg AS uuid), CAST(:tt AS uuid)) RETURNING id::text AS id""", values)[0]
    _record(session, (source, target), "ITEM_LINK_ADDED", str(made["id"]), payload.relation, (task, needed))


def remove_link(session: Session, project_id: str, goal_id: str, link_id: str) -> None:
    """Either side may remove a link."""
    goal, wanted = load_goal(session, project_id, goal_id), require_uuid(link_id)
    row = next((item for item in _rows_of(session, [goal.root_id]) if item["id"] == wanted), None)
    if row is None:
        raise WorkRefused("LINK_NOT_FOUND", 404)
    # A closed goal or an archived project on the other side must not keep a wait alive: only the own side has to be open.
    goal = load_goal(session, project_id, goal.root_id, lock=True)
    require_open(goal)
    session.execute(text("DELETE FROM project_item_links WHERE id = CAST(:id AS uuid)"), {"id": wanted})
    sides = tuple(load_goal(session, str(row[f"{side}_project_id"]), str(row[f"{side}_goal_id"])) for side in ("from", "to"))
    _record(session, sides, "ITEM_LINK_REMOVED", wanted, str(row["relation"]), (row["from_task_id"], row["to_task_id"]))


def _record(session: Session, sides: tuple[GoalLineage, ...], event: str, link_id: str, relation: str,
            tasks: tuple[str | None, str | None]) -> None:
    """In the history of both goals; each names only its own task, never what is on the other side."""
    for goal, task, direction in zip(sides, tasks, ("OUT", "IN"), strict=True):
        record(session, goal, event, {"link_id": link_id, "relation": relation, "direction": direction, "task_id": task},
               f"{event.lower()}:{link_id}")
