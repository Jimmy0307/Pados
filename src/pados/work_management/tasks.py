# SPDX-License-Identifier: AGPL-3.0-only
"""Tasks and subtasks of a goal: create, edit, move, archive, dependencies (``project_task_drafts``).

A task holds text, a place in the tree and the kind of work it asks for. It holds no execution state: nobody can mark
a task as run, passed or accepted here (``states`` reads that from the TaskLoop). The one thing a person can report is
that a manual task, which PADOS can not execute, is finished; it is shown as reported by a person.

Every change names the revision it was made on and locks the goal, so two windows can not overwrite each other and a
dependency can not become circular between the check and the write.
"""
from __future__ import annotations

from typing import Any

from collections.abc import Callable, Mapping
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import require_uuid
from pados.project_goal.repository import stable_hash
from pados.work_kinds import registry
from pados.work_kinds.contract import FieldKind, WorkKind
from pados.work_kinds.inputs import clean
from pados.work_management.common import (
    GoalLineage,
    WorkRefused,
    as_json,
    clean_list,
    clean_text,
    load_goal,
    record,
    require_open,
    rows,
)
from pados.work_management.graph import find_cycle
from pados.work_management.links import refuse_cross_cycle, waiting_from_outside
from pados.work_management.planning import TaskPlanning, clean_planning, planning_of
from pados.work_management.task_records import build_graph, load_dependencies, load_tasks

__all__ = ["build_graph", "load_dependencies", "load_tasks"]

TASKS_MAX = 500
DRAFTS_MAX = 2000  # with the archived ones, which the goal page also lists
DEPTH_MAX = 6
InputBinder = Callable[[WorkKind, Mapping[str, Any]], dict[str, Any]]
TITLE_MAX = 140


class TaskText(BaseModel):
    title: str = Field(max_length=1000)
    description: str = Field(default="", max_length=10_000)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=100)
    work_kind: str | None = Field(default=None, max_length=40)  # an id of ``pados.work_kinds``
    work_inputs: dict[str, Any] = Field(default_factory=dict)  # checked and bound by ``pados.work_kinds.inputs``
    planning: TaskPlanning | None = None  # None: dates, priority, milestone and owner stay as they are


class TaskCreate(TaskText):
    parent_id: str | None = None
    idempotency_key: str = Field(min_length=1, max_length=100)


class TaskEdit(TaskText):
    expected_revision: int = Field(gt=0)


class TaskMove(BaseModel):
    parent_id: str | None = None
    position: int = Field(ge=0, le=TASKS_MAX)
    expected_revision: int = Field(gt=0)


class TaskRevision(BaseModel):
    expected_revision: int = Field(gt=0)


class TaskReport(TaskRevision):
    done: bool


class DependencyAdd(BaseModel):
    depends_on_id: str


def _clean(payload: TaskText, bind: InputBinder | None) -> dict[str, Any]:
    if payload.work_kind is None and payload.work_inputs:
        raise WorkRefused("WORK_INPUT_INVALID", 422)
    kind = registry.work_kind(payload.work_kind) if payload.work_kind is not None else None
    if payload.work_kind is not None and kind is None:
        raise WorkRefused("WORK_KIND_NOT_AVAILABLE", 422)
    inputs = {} if kind is None else (bind or bind_plain)(kind, payload.work_inputs)
    return {"work_inputs": inputs,
            "title": clean_text(payload.title, limit=TITLE_MAX, code="TASK_TITLE_INVALID", required=True),
            "description": clean_text(payload.description, limit=2000, code="TASK_DESCRIPTION_INVALID", lines=True),
            "acceptance_criteria": clean_list(payload.acceptance_criteria, limit=300, code="TASK_CRITERIA_INVALID"),
            "work_kind": payload.work_kind}


def bind_plain(kind: WorkKind, raw: Mapping[str, Any]) -> dict[str, Any]:
    """For a caller without project knowledge: every input except documents and pictures, whose level it would decide."""
    cleaned = clean(kind, raw)
    if any(field.kind in (FieldKind.DOCUMENTS, FieldKind.PICTURES) and cleaned.get(field.name) for field in kind.inputs):
        raise WorkRefused("KNOWLEDGE_NOT_CONFIGURED", 503)
    if any(field.kind is FieldKind.PROJECT_CHECK for field in kind.inputs):
        raise WorkRefused("PROJECT_CHECK_NOT_REGISTERED")  # only a binder of the project knows its commands
    if any(field.kind is FieldKind.LANGUAGE_SERVER for field in kind.inputs):
        raise WorkRefused("LANGUAGE_SERVER_NOT_ALLOWED")
    return cleaned


def _open_goal(session: Session, project_id: str, goal_id: str) -> GoalLineage:
    goal = load_goal(session, project_id, goal_id, lock=True)
    require_open(goal)
    return goal


def _task(tasks: list[dict[str, Any]], task_id: str, revision: int | None = None) -> dict[str, Any]:
    wanted = require_uuid(task_id)
    row = next((item for item in tasks if item["id"] == wanted), None)
    if row is None:
        raise WorkRefused("TASK_NOT_FOUND", 404)
    if revision is not None and int(row["revision"]) != revision:
        raise WorkRefused("TASK_CHANGED_SINCE_READ")
    return row


def _text_of(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in ("title", "description", "acceptance_criteria", "work_kind", "work_inputs")}


def _refuse_cycle(session: Session, goal: GoalLineage, tasks: list[dict[str, Any]], edges: list[tuple[str, str]]) -> None:
    cycle = find_cycle(build_graph(tasks, edges))
    if cycle:
        names = {row["id"]: str(row["title"]) for row in tasks}
        shown = [names[item] for item in cycle[:8]]
        raise WorkRefused("TASK_DEPENDENCY_CYCLE", detail=" → ".join([*shown, shown[0]]))
    refuse_cross_cycle(session, goal, tasks, edges)


def _check_place(session: Session, goal: GoalLineage, tasks: list[dict[str, Any]], edges: list[tuple[str, str]]) -> None:
    graph = build_graph(tasks, edges)
    if any(len(graph.ancestors(task)) >= DEPTH_MAX for task in graph.nodes):
        raise WorkRefused("TASK_TREE_TOO_DEEP", detail=str(DEPTH_MAX))
    _refuse_cycle(session, goal, tasks, edges)


def create_task(session: Session, project_id: str, goal_id: str, payload: TaskCreate,
                bind: InputBinder | None = None) -> dict[str, Any]:
    goal = _open_goal(session, project_id, goal_id)
    content = _clean(payload, bind)
    tasks = load_tasks(session, goal)
    parent = _task(tasks, payload.parent_id)["id"] if payload.parent_id else None
    planned = clean_planning(session, goal.project_id, payload.planning or TaskPlanning(), {})
    stored = {key: value for key, value in content.items() if value or key != "work_inputs"}  # as before inputs existed
    digest = stable_hash({**stored, "parent_id": parent, **({"planning": as_json(planned)} if payload.planning else {})})
    replay = rows(session, "SELECT id::text AS id, content_hash FROM project_task_drafts "
                  "WHERE project_goal_id = CAST(:goal AS uuid) AND idempotency_key = :key",
                  {"goal": goal.root_id, "key": payload.idempotency_key})
    if replay:
        if replay[0]["content_hash"] != digest:
            raise WorkRefused("TASK_IDEMPOTENCY_CONTENT_CONFLICT")
        return replay[0]
    if len(tasks) >= TASKS_MAX or len(load_tasks(session, goal, archived=True)) >= DRAFTS_MAX:
        raise WorkRefused("TASK_LIMIT_REACHED", detail=str(TASKS_MAX))
    position = sum(row["parent_id"] == parent for row in tasks)
    probe = {"id": "new", "parent_id": parent, "title": content["title"], "position": position}
    _check_place(session, goal, [*tasks, probe], load_dependencies(session, goal))
    row = rows(session, """
        INSERT INTO project_task_drafts(project_id, project_goal_id, parent_id, title, description,
          acceptance_criteria, work_kind, work_inputs, position, content_hash, idempotency_key, start_date, due_date, priority,
          milestone_id, owner_label)
        VALUES (CAST(:project AS uuid), CAST(:goal AS uuid), CAST(:parent AS uuid), :title, :description,
          CAST(:criteria AS jsonb), :work_kind, CAST(:inputs AS jsonb), :position, :digest, :key, :start_date, :due_date,
          :priority, CAST(:milestone_id AS uuid), :owner_label) RETURNING id::text AS id""",
               {**planned, "project": goal.project_id, "goal": goal.root_id, "parent": parent, "position": position,
                "title": content["title"], "description": content["description"], "work_kind": content["work_kind"],
                "criteria": as_json(content["acceptance_criteria"]), "digest": digest,
                "inputs": as_json(content["work_inputs"]), "key": payload.idempotency_key})[0]
    record(session, goal, "TASK_CREATED", {"task_id": row["id"], "parent_id": parent, "after": content,
                                             **({"planning": planned} if payload.planning else {})},
           f"task-created:{row['id']}")
    return row


def edit_task(session: Session, project_id: str, goal_id: str, task_id: str, payload: TaskEdit,
              bind: InputBinder | None = None) -> None:
    goal = _open_goal(session, project_id, goal_id)
    tasks = load_tasks(session, goal)
    row, content = _task(tasks, task_id, payload.expected_revision), _clean(payload, bind)
    before, had = _text_of(row), planning_of(row)
    planned = clean_planning(session, goal.project_id, payload.planning, row) if payload.planning else had
    if content == before and planned == had:
        return
    # A report of "finished" was about the old text, so it does not survive a change of the text. Dates, priority,
    # milestone and owner are not what was reported finished: changing them keeps the report.
    session.execute(text(
        """
        UPDATE project_task_drafts SET title = :title, description = :description, work_kind = :work_kind,
          work_inputs = CAST(:inputs AS jsonb), acceptance_criteria = CAST(:criteria AS jsonb), revision = revision + 1, updated_at = now(),
          reported_done_at = CASE WHEN :text_changed THEN NULL ELSE reported_done_at END, start_date = :start_date,
          due_date = :due_date, priority = :priority, milestone_id = CAST(:milestone_id AS uuid),
          owner_label = :owner_label WHERE id = CAST(:id AS uuid)
        """), {**planned, "id": row["id"], "text_changed": content != before, "title": content["title"], "description": content["description"],
               "work_kind": content["work_kind"], "inputs": as_json(content["work_inputs"]), "criteria": as_json(content["acceptance_criteria"])})
    if content != before:
        _changed(session, goal, row, "TASK_EDITED", {"before": before, "after": content})
    if planned != had:
        _changed(session, goal, row, "TASK_PLANNED", {"before": had, "after": planned})


def _changed(session: Session, goal: GoalLineage, row: dict[str, Any], event: str, payload: dict[str, Any]) -> None:
    record(session, goal, event, {"task_id": row["id"], "title": row["title"], **payload},
           f"{event.lower()}:{row['id']}:{row['revision']}")


def move_task(session: Session, project_id: str, goal_id: str, task_id: str, payload: TaskMove) -> None:
    """Place a task under a parent (or at the top) at a position; the other siblings close up around it."""
    goal = _open_goal(session, project_id, goal_id)
    tasks = load_tasks(session, goal)
    row = _task(tasks, task_id, payload.expected_revision)
    parent = _task(tasks, payload.parent_id)["id"] if payload.parent_id else None
    if parent == row["id"] or row["id"] in (build_graph(tasks, []).ancestors(parent) if parent else ()):
        raise WorkRefused("TASK_MOVE_INTO_ITSELF")
    siblings = [item["id"] for item in tasks if item["parent_id"] == parent and item["id"] != row["id"]]
    place = min(payload.position, len(siblings))
    order = [*siblings[:place], row["id"], *siblings[place:]]
    moved = [{**item, "parent_id": parent} if item["id"] == row["id"] else item for item in tasks]
    _check_place(session, goal, moved, load_dependencies(session, goal))
    session.execute(text("UPDATE project_task_drafts SET parent_id = CAST(:parent AS uuid), revision = revision + 1, "
                         "updated_at = now() WHERE id = CAST(:id AS uuid)"), {"id": row["id"], "parent": parent})
    _renumber(session, order)
    if parent != row["parent_id"]:
        _renumber(session, [item["id"] for item in tasks
                            if item["parent_id"] == row["parent_id"] and item["id"] != row["id"]])
    _changed(session, goal, row, "TASK_MOVED", {"from": {"parent_id": row["parent_id"], "position": row["position"]},
                                                "to": {"parent_id": parent, "position": place}})


def _renumber(session: Session, order: list[str]) -> None:
    session.execute(text(
        """
        UPDATE project_task_drafts t SET position = o.place - 1
        FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS o(id, place) WHERE t.id = o.id
        """), {"ids": order})


def archive_task(session: Session, project_id: str, goal_id: str, task_id: str, revision: int) -> None:
    """Archive a task with its subtasks. Refused while a task outside still waits for one of them."""
    goal = _open_goal(session, project_id, goal_id)
    tasks = load_tasks(session, goal)
    row = _task(tasks, task_id, revision)
    edges = load_dependencies(session, goal)
    graph = build_graph(tasks, edges)
    gone = {item for item in graph.nodes if item == row["id"] or row["id"] in graph.ancestors(item)}
    names = {item["id"]: str(item["title"]) for item in tasks}
    holding = list(dict.fromkeys(names[task] for task, needed in edges
                                 if needed in gone and task in names and task not in gone))
    holding += waiting_from_outside(session, goal, gone)
    if holding:
        raise WorkRefused("TASK_HAS_DEPENDENTS", detail=", ".join(holding[:5]))
    session.execute(text("UPDATE project_task_drafts SET archived_at = now(), revision = revision + 1, "
                         "updated_at = now() WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": sorted(gone)})
    _renumber(session, [item["id"] for item in tasks
                        if item["parent_id"] == row["parent_id"] and item["id"] != row["id"]])
    _changed(session, goal, row, "TASK_ARCHIVED", {"task_ids": sorted(gone)})


def restore_task(session: Session, project_id: str, goal_id: str, task_id: str, revision: int) -> None:
    """Bring one archived task back, at the end of its parent (or of the top when the parent is archived)."""
    goal = _open_goal(session, project_id, goal_id)
    everything = load_tasks(session, goal, archived=True)
    row = _task(everything, task_id, revision)
    if row["archived_at"] is None:
        return
    tasks = [item for item in everything if item["archived_at"] is None]
    if len(tasks) >= TASKS_MAX:
        raise WorkRefused("TASK_LIMIT_REACHED", detail=str(TASKS_MAX))
    parent = row["parent_id"] if any(item["id"] == row["parent_id"] for item in tasks) else None
    position = sum(item["parent_id"] == parent for item in tasks)
    _check_place(session, goal, [*tasks, {**row, "parent_id": parent, "position": position}],
                 load_dependencies(session, goal))
    session.execute(text("UPDATE project_task_drafts SET archived_at = NULL, parent_id = CAST(:parent AS uuid), "
                         "position = :position, revision = revision + 1, updated_at = now() "
                         "WHERE id = CAST(:id AS uuid)"), {"id": row["id"], "parent": parent, "position": position})
    _changed(session, goal, row, "TASK_RESTORED", {"parent_id": parent})


def report_task(session: Session, project_id: str, goal_id: str, task_id: str, payload: TaskReport) -> None:
    """A person says a manual task is finished (or takes that back). Not a verification and not an acceptance."""
    goal = _open_goal(session, project_id, goal_id)
    tasks = load_tasks(session, goal)
    row = _task(tasks, task_id, payload.expected_revision)
    if row["work_kind"] is not None:
        raise WorkRefused("TASK_STATE_COMES_FROM_EXECUTION")
    if any(item["parent_id"] == row["id"] for item in tasks):
        raise WorkRefused("TASK_STATE_COMES_FROM_SUBTASKS")
    session.execute(text("UPDATE project_task_drafts SET revision = revision + 1, updated_at = now(), "
                         "reported_done_at = CASE WHEN :done THEN now() END WHERE id = CAST(:id AS uuid)"),
                    {"id": row["id"], "done": payload.done})
    _changed(session, goal, row, "TASK_REPORTED_DONE" if payload.done else "TASK_REPORT_WITHDRAWN", {})


def _foreign_task(session: Session, goal: GoalLineage, task_id: str) -> WorkRefused:
    """Why a task that is not in this goal can not be a dependency; nothing about the other task is told."""
    row = session.execute(text("SELECT project_id::text FROM project_task_drafts WHERE id = CAST(:id AS uuid) "
                               "AND archived_at IS NULL"), {"id": require_uuid(task_id)}).scalar_one_or_none()
    if row is None:
        return WorkRefused("TASK_NOT_FOUND", 404)
    return WorkRefused("TASK_DEPENDENCY_CROSS_GOAL" if row == goal.project_id else "TASK_DEPENDENCY_CROSS_PROJECT")


def add_dependency(session: Session, project_id: str, goal_id: str, task_id: str, depends_on_id: str) -> None:
    goal = _open_goal(session, project_id, goal_id)
    tasks = load_tasks(session, goal)
    task, needed = _task(tasks, task_id), require_uuid(depends_on_id)
    if all(row["id"] != needed for row in tasks):
        raise _foreign_task(session, goal, needed)
    edges = load_dependencies(session, goal)
    if (task["id"], needed) in edges:
        return
    if task["id"] == needed:
        raise WorkRefused("TASK_DEPENDENCY_CYCLE", detail=f"{task['title']} → {task['title']}")
    _refuse_cycle(session, goal, tasks, [*edges, (task["id"], needed)])
    _write_dependency(session, goal, task, needed, add=True)


def remove_dependency(session: Session, project_id: str, goal_id: str, task_id: str, depends_on_id: str) -> None:
    goal = _open_goal(session, project_id, goal_id)
    task, needed = _task(load_tasks(session, goal), task_id), require_uuid(depends_on_id)
    if (task["id"], needed) in load_dependencies(session, goal):
        _write_dependency(session, goal, task, needed, add=False)


def _write_dependency(session: Session, goal: GoalLineage, task: dict[str, Any], needed: str, *, add: bool) -> None:
    session.execute(text(
        "INSERT INTO project_task_draft_dependencies(project_goal_id, task_id, depends_on_id) "
        "VALUES (CAST(:goal AS uuid), CAST(:task AS uuid), CAST(:needed AS uuid))" if add else
        "DELETE FROM project_task_draft_dependencies WHERE project_goal_id = CAST(:goal AS uuid) "
        "AND task_id = CAST(:task AS uuid) AND depends_on_id = CAST(:needed AS uuid)"),
        {"goal": goal.root_id, "task": task["id"], "needed": needed})
    session.execute(text("UPDATE project_task_drafts SET revision = revision + 1, updated_at = now() "
                         "WHERE id = CAST(:id AS uuid)"), {"id": task["id"]})
    _changed(session, goal, task, "TASK_DEPENDENCY_ADDED" if add else "TASK_DEPENDENCY_REMOVED",
             {"depends_on_id": needed})
