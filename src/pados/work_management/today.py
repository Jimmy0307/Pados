# SPDX-License-Identifier: AGPL-3.0-only
"""今天: one overview of all projects that are not archived. PROJECTION ONLY; nothing starts from here.

The suggested order is a fixed rule over what the pages already show, not a judgement of a model. It lists work a
person or a plan can take up now, and each entry says which of the rules put it there:

1. a decision waits for the person, the oldest first
2. an open task is past its due date, the earliest first
3. it is due within the next seven days
4. its priority is urgent or high
5. unfinished work waits for it, the most first
6. the rest

Ties are settled by due date, priority, how much waits for it, the order the person gave the projects (then their names), and
the place in the goal. A question that nothing in PADOS can answer (``NO_PAGE``) is no decision that waits for the person.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy.orm import Session

from pados.execution.context import redact
from pados.work_management import goals as goal_service
from pados.work_management import portfolio
from pados.work_management.common import ARCHIVED_PROJECT, WorkRefused, rows
from pados.work_management.decisions import decision_queue
from pados.work_management.links import link_views
from pados.work_management.planning import PRIORITY_ORDER, overdue
from pados.work_management.runs import list_runs
from pados.work_management.workset import WorkSet, progress, read_work

GOALS_MAX, COUNTED_MAX, LIST_MAX, SUGGESTED_MAX = 300, 600, 50, 12
SOON_DAYS, ACCEPTED_DAYS = 7, 14
_ACCEPTED = """
    SELECT d.candidate_id::text AS id, c.project_id::text AS project_id, p.name AS project_name, g.objective,
           c.loop_id::text AS loop_id, d.decided_at AS accepted_at
    FROM result_acceptance_decisions d JOIN result_acceptance_candidates c ON c.candidate_id = d.candidate_id
    JOIN projects p ON p.id = c.project_id JOIN task_loops l ON l.id = c.loop_id JOIN task_goals g ON g.id = l.task_goal_id
    WHERE d.decision = 'APPROVE' AND p.status <> :archived AND d.decided_at > now() - make_interval(days => :days)
    ORDER BY d.decided_at DESC LIMIT :limit"""
_FAR: Final = date.max


def day_of_person(value: date | None) -> date:
    """The day where the person is. Only a day that is today somewhere on earth is accepted."""
    now = datetime.now(UTC).date()
    if value is None:
        return datetime.now().astimezone().date()
    if abs((value - now).days) > 1:
        raise WorkRefused("TODAY_IS_NOT_A_CURRENT_DATE", 422)
    return value


def _due_mark(due: date | None, state: str, today: date) -> str | None:
    if overdue(due, state, today):
        return "OVERDUE"
    soon = due is not None and today <= due < today + timedelta(days=SOON_DAYS)
    return "DUE_SOON" if soon and state != "DONE" else None


def _reasons(task: Mapping[str, Any], unlocks: int, today: date) -> list[dict[str, Any]]:
    due, found = task["due_date"], []
    mark = _due_mark(due, task["state"], today)
    if mark:
        found.append({"code": mark, "days": abs((due - today).days)})
    if task["priority"] in {"URGENT", "HIGH"}:
        found.append({"code": f"PRIORITY_{task['priority']}"})
    if unlocks:
        found.append({"code": "UNLOCKS", "count": unlocks})
    if task["state"] == "FAILED":
        found.append({"code": "FAILED_BEFORE"})
    return found or [{"code": "READY"}]


_RULE: Final = {"OVERDUE": 2, "DUE_SOON": 3, "PRIORITY_URGENT": 4, "PRIORITY_HIGH": 4, "UNLOCKS": 5}


def suggest(tasks: Sequence[Mapping[str, Any]], waited_for: Mapping[str, int], today: date) -> list[dict[str, Any]]:
    """The open tasks that can be taken up now, in the order of the rules above. ``tasks`` are in reading order."""
    ranked = []
    for place, task in enumerate(tasks):
        if task["subtasks"] or task["state"] not in {"READY", "FAILED"}:
            continue
        unlocks = waited_for.get(str(task["id"]), 0)
        reasons = _reasons(task, unlocks, today)
        rule = min(_RULE.get(str(reason["code"]), 6) for reason in reasons)
        key = (rule, task["due_date"] or _FAR, PRIORITY_ORDER[str(task["priority"])], -unlocks, place)
        ranked.append((key, {**_item(task), "rule": rule, "reasons": reasons}))
    return [entry for _, entry in sorted(ranked, key=lambda pair: pair[0])]


def _item(task: Mapping[str, Any]) -> dict[str, Any]:
    keep = ("project_id", "project_name", "goal_id", "goal_objective", "title", "state", "due_date", "priority",
            "owner_label", "work_kind")
    return {"kind": "TASK", "task_id": task["id"], **{key: task[key] for key in keep}}


def _waited_for(work: WorkSet) -> Counter[str]:
    """How many unfinished tasks wait for each task, inside its goal and from other goals."""
    counted: Counter[str] = Counter()
    for row in work.every_task():
        if row["state"] != "DONE":
            counted.update(row["depends_on"])
    counted.update(str(link.target.task_id) for link in work.links
                   if link.relation == "DEPENDS_ON" and link.target.task_id and not link.source.finished
                   and not link.source.gone)
    return counted


def _dated(work: WorkSet, tasks: Sequence[Mapping[str, Any]], names: Mapping[str, str], today: date,
           mark: str) -> list[dict[str, Any]]:
    """Tasks without subtasks, and goals, by due date."""
    found = [_item(task) for task in tasks if _due_mark(task["due_date"], task["state"], today) == mark]
    for goal in work.goals:
        done = progress(work.tasks[goal.root_id])
        state = "DONE" if done["total"] and done["done"] == done["total"] else "OPEN"
        due = work.schedules[goal.root_id]["due_date"]
        if _due_mark(due, state, today) == mark:
            found.append({"kind": "GOAL", "task_id": None, "project_id": goal.project_id,
                          "project_name": names[goal.project_id], "goal_id": goal.root_id,
                          "goal_objective": goal.current["objective"], "title": goal.current["objective"],
                          "state": state, "due_date": due})
    return sorted(found, key=lambda item: (item["due_date"], item["project_name"], item["title"]))


def _blocked(work: WorkSet, tasks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Tasks that wait, with what they wait for, and tasks whose run failed."""
    titles = {str(row["id"]): str(row["title"]) for row in tasks}
    views = {str(view["id"]): view for view in link_views(work.links, {goal.root_id for goal in work.goals})
             if view["direction"] == "OUT"}
    return [{**_item(task), "waiting_for": [titles.get(item, item) for item in task["waiting_for"]],
             "waiting_outside": [{key: views[item][key] for key in ("withheld", "title", "project_name")}
                                 for item in task["waiting_outside"]]}
            for task in tasks if not task["subtasks"] and task["state"] in {"BLOCKED", "FAILED"}]


def today_view(session: Session, factory: Path | None, today: date) -> dict[str, Any]:
    projects = portfolio.active_projects(session)
    names = {str(row["id"]): str(row["name"]) for row in projects}
    lineages = [goal for project_id in names for goal in goal_service.list_goals(session, project_id)]
    open_goals = [goal for goal in lineages if not goal.closed]
    work = read_work(session, open_goals[:GOALS_MAX])
    reached = [goal for goal in portfolio.counted_goals(lineages) if goal.closed]
    everything = read_work(session, [*open_goals, *reached][:COUNTED_MAX]) if reached else work
    tasks = [{**row, "project_id": goal.project_id, "project_name": names[goal.project_id],
              "goal_objective": goal.current["objective"]} for goal in work.goals for row in work.tasks[goal.root_id]]
    queue = decision_queue(session, factory)
    decisions = [{key: item[key] for key in ("id", "kind", "where", "title", "project_id", "project_name", "goal_id",
                                             "created_at")} for item in queue["items"] if item["where"] != "NO_PAGE"]
    runs = list_runs(session)
    running = [row for row in (*runs["loops"], *runs["jobs"]) if not row["finished"]]
    leaves = [task for task in tasks if not task["subtasks"]]
    sections = {"overdue": _dated(work, leaves, names, today, "OVERDUE"),
                "due_soon": _dated(work, leaves, names, today, "DUE_SOON"), "running": running,
                "blocked": _blocked(work, tasks), "decisions": decisions,
                "accepted": _accepted(session)}
    suggested = [*({**item, "kind": "DECISION", "rule": 1, "reasons": [{"code": "WAITS_FOR_YOU"}]}
                   for item in sorted(decisions, key=lambda item: str(item["created_at"]))),
                 *suggest(tasks, _waited_for(work), today)]
    return {"projection": "pados.work.today.v1", "authority": "PROJECTION_ONLY", "today": today,
            "soon_days": SOON_DAYS, "accepted_days": ACCEPTED_DAYS, "projects": len(projects),
            "quiet_days": portfolio.QUIET_DAYS, "portfolio": portfolio.project_entries(projects, everything, today),
            "conflicts": portfolio.date_conflicts(work, names, today),
            "counts": {name: len(found) for name, found in sections.items()},
            **{name: found[:LIST_MAX] for name, found in sections.items()}, "suggested": suggested[:SUGGESTED_MAX],
            "goals": _progress(work, names, today), "truncated": len(open_goals) > GOALS_MAX or len(open_goals) + len(reached) > COUNTED_MAX or bool(queue["truncated"])
            or any(runs["open_left_out"].values())}


def _accepted(session: Session) -> list[dict[str, Any]]:
    found = rows(session, _ACCEPTED, {"archived": ARCHIVED_PROJECT, "days": ACCEPTED_DAYS, "limit": LIST_MAX})
    return [{**row, "objective": redact(str(row["objective"]))} for row in found]


def _progress(work: WorkSet, names: Mapping[str, str], today: date) -> list[dict[str, Any]]:
    found = []
    for goal in work.goals:
        own = work.tasks[goal.root_id]
        done = progress(own)
        state = "DONE" if done["total"] and done["done"] == done["total"] else "OPEN"
        due = work.schedules[goal.root_id]["due_date"]
        found.append({"id": goal.root_id, "project_id": goal.project_id, "project_name": names[goal.project_id],
                      "objective": goal.current["objective"], "status": goal.current["status"], "due_date": due, **done,
                      "overdue": overdue(due, state, today)})
    return found
