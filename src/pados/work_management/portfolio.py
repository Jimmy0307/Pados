# SPDX-License-Identifier: AGPL-3.0-only
"""How far each project is, which ones have gone quiet, the order a person gave them, and dates that collide between them.

Progress counts what the goal pages count: the tasks without subtasks of the open and the reached goals. A goal that was
given up or replaced does not count. A project is quiet when nothing was recorded in it for ``QUIET_DAYS`` days; that is
said with the date, never guessed from how little there is to do. The order is a person's and is kept with the project.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.work_management import goals as goal_service
from pados.work_management.common import ARCHIVED_PROJECT, GoalLineage, WorkRefused, rows
from pados.work_management.links import link_views
from pados.work_management.planning import overdue
from pados.work_management.workset import WorkSet, progress, read_work

QUIET_DAYS, SAME_DAY_AHEAD, CONFLICTS_MAX, PROJECTS_MAX = 14, 60, 20, 500
REACHED: Final = frozenset({"ACHIEVED", "PARTIALLY_ACHIEVED"})
_ORDER_KEY = "today_order"
_PROJECTS = """
    SELECT p.id::text AS id, p.name, GREATEST(p.created_at, seen.at) AS last_activity_at FROM projects p
    LEFT JOIN (SELECT project_id, max(at) AS at FROM (
        SELECT project_id, max(event_time) AS at FROM project_goal_events GROUP BY 1
        UNION ALL SELECT project_id, max(event_time) FROM control_sync_events GROUP BY 1
        UNION ALL SELECT project_id, max(event_time) FROM task_loop_events GROUP BY 1
        UNION ALL SELECT project_id, max(created_at) FROM memory_records GROUP BY 1) every GROUP BY 1) seen ON seen.project_id = p.id
    WHERE (CAST(:id AS uuid) IS NULL AND p.status <> :archived) OR p.id = CAST(:id AS uuid)
    ORDER BY CASE WHEN p.configuration->>'today_order' ~ '^[0-9]{1,6}$' THEN (p.configuration->>'today_order')::int END
      NULLS LAST, p.name, p.id"""


class ProjectOrder(BaseModel):
    """``expected`` is the order the page showed: a newer order, or a new project, is not overwritten unseen."""

    order: list[str] = Field(min_length=1, max_length=PROJECTS_MAX)
    expected: list[str] = Field(min_length=1, max_length=PROJECTS_MAX)


def active_projects(session: Session, project_id: str | None = None) -> list[dict[str, Any]]:
    """The projects that are not archived, in the person's order; those without a place follow by name. Or just the one
    that is asked for, also when it is archived."""
    return rows(session, _PROJECTS, {"archived": ARCHIVED_PROJECT, "id": project_id})


def set_order(session: Session, payload: ProjectOrder) -> None:
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('project-order', 0))"))
    current = [str(row["id"]) for row in active_projects(session)]
    if payload.expected != current:
        raise WorkRefused("PROJECT_ORDER_CHANGED_SINCE_READ")
    if sorted(payload.order) != sorted(current):
        raise WorkRefused("PROJECT_ORDER_INCOMPLETE", 422)
    if payload.order == current and _all_placed(session, current):
        return
    session.execute(text("UPDATE projects SET configuration = jsonb_set(configuration, ARRAY[CAST(:key AS text)], "
                         "to_jsonb(CAST(:place AS int))) WHERE id = CAST(:id AS uuid)"),
                    [{"key": _ORDER_KEY, "place": place, "id": item} for place, item in enumerate(payload.order)])
    # Belongs to no project: putting a project in its place is no activity in it.
    control_service.append_sync_event(session, None, "PROJECT_ORDER_SET", {"order": payload.order})


def _all_placed(session: Session, projects: Sequence[str]) -> bool:
    found = rows(session, "SELECT count(*) AS n FROM projects WHERE id = ANY(CAST(:ids AS uuid[])) AND configuration ? :key",
                 {"ids": list(projects), "key": _ORDER_KEY})
    return int(found[0]["n"]) == len(projects)


def counted_goals(found: Iterable[GoalLineage]) -> list[GoalLineage]:
    return [goal for goal in found if not goal.closed or goal.current["status"] in REACHED]


def _finished(work: WorkSet, goal: GoalLineage) -> bool:
    done = progress(work.tasks[goal.root_id])
    return goal.closed or (done["total"] > 0 and done["done"] == done["total"])


def _entry(project: Mapping[str, Any], work: WorkSet, today: date) -> dict[str, Any]:
    goals = [goal for goal in work.goals if goal.project_id == project["id"]]
    done = [progress(work.tasks[goal.root_id]) for goal in goals]
    late = sum(overdue(row["due_date"], row["state"], today) for goal in goals if not goal.closed
               for row in work.tasks[goal.root_id] if not row["subtasks"])
    last = project["last_activity_at"]
    days = max((datetime.now(UTC) - last).days, 0)
    return {"id": project["id"], "name": project["name"], "last_activity_at": last, "quiet_for_days": days,
            "quiet": days >= QUIET_DAYS, "goals_open": sum(not goal.closed for goal in goals),
            "goals_reached": sum(goal.closed for goal in goals), "tasks_done": sum(item["done"] for item in done),
            "tasks_total": sum(item["total"] for item in done), "overdue": late}


def project_entries(projects: Sequence[Mapping[str, Any]], work: WorkSet, today: date) -> list[dict[str, Any]]:
    return [_entry(project, work, today) for project in projects]


def project_progress(session: Session, project_id: str, today: date) -> dict[str, Any]:
    """The same numbers for one project, for its own page."""
    found = active_projects(session, project_id)
    if not found:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    work = read_work(session, counted_goals(goal_service.list_goals(session, project_id)))
    goals = [{"id": goal.root_id, "objective": goal.current["objective"], "status": goal.current["status"],
              "closed": goal.closed, "due_date": work.schedules[goal.root_id]["due_date"],
              **progress(work.tasks[goal.root_id])} for goal in work.goals]
    return {"projection": "pados.work.project-progress.v1", "authority": "PROJECTION_ONLY", "quiet_days": QUIET_DAYS,
            "project": _entry(found[0], work, today), "goals": goals}


def _too_early(work: WorkSet, names: Mapping[str, str]) -> list[dict[str, Any]]:
    """Unfinished work that is due before what it waits for in another project. A withheld item tells no name, no date."""
    tasks = {str(row["id"]): row for row in work.every_task()}
    shown = {str(view["id"]): view for view in link_views(work.links, {goal.root_id for goal in work.goals})
             if view["direction"] == "OUT"}
    found = []
    for link in work.links:
        view, source, target = shown.get(link.id), link.source, link.target
        if (view is None or link.relation != "DEPENDS_ON" or source.project_id == target.project_id or source.finished
                or target.finished or source.due_date is None or target.due_date is None
                or source.due_date >= target.due_date or source.project_id not in names):
            continue
        title = tasks[source.task_id]["title"] if source.task_id in tasks else source.title
        found.append({"project_id": source.project_id, "project_name": names[source.project_id], "goal_id": source.goal_id,
                      "task_id": source.task_id, "title": title, "due_date": source.due_date,
                      "other": {key: view[key] for key in ("withheld", "title", "project_name", "due_date")}})
    return sorted(found, key=lambda item: (item["due_date"], item["project_name"], item["title"]))


def _same_day(work: WorkSet, names: Mapping[str, str], today: date) -> list[dict[str, Any]]:
    """Days from today on where unfinished work of two or more projects is due."""
    days: dict[date, list[dict[str, Any]]] = {}
    for goal in work.goals:
        if goal.closed:
            continue
        place = {"project_id": goal.project_id, "project_name": names[goal.project_id], "goal_id": goal.root_id}
        due = work.schedules[goal.root_id]["due_date"]
        if due is not None and not _finished(work, goal):
            days.setdefault(due, []).append({**place, "task_id": None, "title": goal.current["objective"]})
        for row in work.tasks[goal.root_id]:
            if row["due_date"] is not None and row["state"] != "DONE" and not row["subtasks"]:
                days.setdefault(row["due_date"], []).append({**place, "task_id": row["id"], "title": row["title"]})
    until = today + timedelta(days=SAME_DAY_AHEAD)
    return [{"date": day, "items": items} for day, items in sorted(days.items())
            if today <= day <= until and len({item["project_id"] for item in items}) > 1]


def date_conflicts(work: WorkSet, names: Mapping[str, str], today: date) -> dict[str, Any]:
    early, same = _too_early(work, names), _same_day(work, names, today)
    return {"too_early": early[:CONFLICTS_MAX], "same_day": same[:CONFLICTS_MAX],
            "count": len(early) + len(same), "ahead_days": SAME_DAY_AHEAD}
