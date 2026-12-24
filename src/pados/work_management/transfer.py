# SPDX-License-Identifier: AGPL-3.0-only
"""Take the goals, tasks, dependencies and dates of a project out as a file, and into a project again.

The JSON file (``SCHEMA``) holds text and planning only. It has no ids of this installation, no state, no report that a
manual task is finished, no approval, run or result. An import makes new draft goals through the same services as the
pages, so every rule (length, secrets, circles, limits) is the same and nothing is confirmed or started by it.

``preview_import`` does the whole import and takes it back, so what it says is what the import will do. The import then
needs the digest of the file that was previewed.

A file from a project with a higher classification can not go into a project with a lower one.

The CSV file is for a spreadsheet and can not be imported. A cell that a spreadsheet would run as a formula gets a
leading apostrophe.
"""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, Final, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control.product_projects import project_view
from pados.project_goal.repository import stable_hash
from pados.work_kinds import registry
from pados.work_kinds.contract import FieldKind
from pados.work_management import goals as goal_service
from pados.work_management import planning, tasks
from pados.work_management.common import WorkRefused, require_live_project, rows
from pados.work_management.links import level_of
from pados.work_management.workset import WorkSet, read_work

SCHEMA: Final = "pados.project-plan-export.v1"
IMPORTED: Final = "PROJECT_PLAN_IMPORTED"
FILE_MAX_BYTES, GOALS_MAX, TASKS_MAX = 2_000_000, 50, 1000
Key = str


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FileMilestone(_Part):
    key: Key = Field(min_length=1, max_length=40)
    title: str = Field(max_length=1000)
    due_date: date | None = None


class FileTask(_Part):
    key: Key = Field(min_length=1, max_length=40)
    parent: Key | None = None
    title: str = Field(max_length=1000)
    description: str = Field(default="", max_length=10_000)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=100)
    work_kind: str | None = Field(default=None, max_length=40)
    work_inputs: dict[str, Any] = Field(default_factory=dict)  # without documents: those belong to one installation
    start_date: date | None = None
    due_date: date | None = None
    priority: planning.Priority = "NORMAL"
    milestone: Key | None = None
    owner_label: str = Field(default="", max_length=1000)
    depends_on: list[Key] = Field(default_factory=list, max_length=500)


class FileGoal(_Part):
    objective: str = Field(max_length=10_000)
    desired_outcomes: list[str] = Field(max_length=100)
    success_criteria: list[str] = Field(max_length=100)
    constraints: list[str] = Field(default_factory=list, max_length=100)
    start_date: date | None = None
    due_date: date | None = None
    tasks: list[FileTask] = Field(default_factory=list, max_length=tasks.TASKS_MAX)


class FileProject(_Part):
    name: str = Field(max_length=1000)
    description: str = Field(default="", max_length=20_000)
    classification: str = Field(max_length=40)


class FileLeftOut(_Part):
    links_to_other_goals: int = Field(default=0, ge=0)
    closed_goals: int = Field(default=0, ge=0)


class PlanFile(_Part):
    schema_version: Literal["pados.project-plan-export.v1"]
    exported_at: datetime
    project: FileProject
    milestones: list[FileMilestone] = Field(default_factory=list, max_length=planning.MILESTONES_MAX)
    goals: list[FileGoal] = Field(max_length=GOALS_MAX)
    left_out: FileLeftOut = FileLeftOut()


class ImportPreview(BaseModel):
    document: dict[str, Any]


class ImportApply(ImportPreview):
    expected_digest: str = Field(min_length=64, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=80)


# --- export -----------------------------------------------------------------------------------------------------------
def _open_work(session: Session, project_id: str) -> tuple[WorkSet, int]:
    """The open goals in the order they were made, and how many closed ones stay behind."""
    found = list(reversed(goal_service.list_goals(session, project_id)))
    open_goals = [goal for goal in found if not goal.closed]
    if len(open_goals) > GOALS_MAX:
        raise WorkRefused("EXPORT_TOO_LARGE", detail=f"{len(open_goals)}/{GOALS_MAX}")
    return read_work(session, open_goals), len(found) - len(open_goals)


def _portable_inputs(row: Mapping[str, Any]) -> dict[str, Any]:
    kind = registry.work_kind(str(row["work_kind"]))
    bound_here = (FieldKind.DOCUMENTS, FieldKind.PICTURES)  # they name what only this project has
    names = {field.name for field in kind.inputs if field.kind not in bound_here} if kind else set()
    return {name: value for name, value in row["work_inputs"].items() if name in names}


def _file_task(row: Mapping[str, Any], keys: Mapping[str, str], stones: Mapping[str, str]) -> FileTask:
    return FileTask(key=keys[row["id"]], parent=keys.get(str(row["parent_id"])), title=row["title"],
                    description=row["description"], acceptance_criteria=row["acceptance_criteria"],
                    work_kind=row["work_kind"], work_inputs=_portable_inputs(row), start_date=row["start_date"], due_date=row["due_date"],
                    priority=row["priority"], milestone=stones.get(str(row["milestone_id"])),
                    owner_label=row["owner_label"], depends_on=[keys[item] for item in row["depends_on"]])


def export_project(session: Session, project_id: str) -> dict[str, Any]:
    project, (work, closed) = project_view(session, project_id), _open_work(session, project_id)
    everything = work.every_task()
    keys = {str(row["id"]): f"t{index}" for index, row in enumerate(everything, 1)}
    used = {str(row["milestone_id"]) for row in everything}
    milestones = [row for row in planning.list_milestones(session, project_id)
                  if row["archived_at"] is None or row["id"] in used]
    stones = {str(row["id"]): f"m{index}" for index, row in enumerate(milestones, 1)}
    level = rows(session, "SELECT classification FROM projects WHERE id = CAST(:id AS uuid)", {"id": project_id})[0]
    made = PlanFile(
        schema_version=SCHEMA, exported_at=datetime.now(UTC),
        project=FileProject(name=project["name"], description=project["description"],
                            classification=level_of(level["classification"]).value),
        milestones=[FileMilestone(key=stones[row["id"]], title=row["title"], due_date=row["due_date"])
                    for row in milestones],
        goals=[FileGoal(objective=goal.current["objective"], desired_outcomes=goal.current["desired_outcomes"],
                        success_criteria=goal.current["success_criteria"], constraints=goal.current["constraints_json"],
                        start_date=work.schedules[goal.root_id]["start_date"],
                        due_date=work.schedules[goal.root_id]["due_date"],
                        tasks=[_file_task(row, keys, stones) for row in work.tasks[goal.root_id]]) for goal in work.goals],
        left_out=FileLeftOut(links_to_other_goals=len(work.links), closed_goals=closed))
    return {"file_name": f"{_file_stem(project)}-plan.json", "document": made.model_dump(mode="json")}


def _file_stem(project: Mapping[str, Any]) -> str:
    """The folder name of the project: plain characters only, whatever the project is called."""
    return f"pados-{project['folder'] or 'project'}"


_FORMULA: Final = ("=", "+", "-", "@", "\t", "\r", "＝", "＋", "－", "＠")
CSV_COLUMNS: Final = ("goal", "task", "level", "parent", "state", "state_source", "priority", "owner", "start_date",
                      "due_date", "milestone", "waits_for", "done_by", "description", "acceptance_criteria")


def csv_cell(value: object) -> str:
    """Text a spreadsheet shows as it is. White space before a formula does not hide it."""
    shown = "" if value is None else str(value)
    return f"'{shown}" if shown.startswith(_FORMULA) or shown.lstrip().startswith(_FORMULA) else shown


def export_csv(session: Session, project_id: str) -> dict[str, Any]:
    project, (work, _) = project_view(session, project_id), _open_work(session, project_id)
    stones = {str(row["id"]): row["title"] for row in planning.list_milestones(session, project_id)}
    titles = {str(row["id"]): str(row["title"]) for row in work.every_task()}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for goal in work.goals:
        for row in work.tasks[goal.root_id]:
            writer.writerow([csv_cell(value) for value in (
                goal.current["objective"], row["title"], len(work.graph.ancestors(row["id"])) + 1,
                titles.get(str(row["parent_id"]), ""), row["state"], row["source"], row["priority"], row["owner_label"],
                row["start_date"], row["due_date"], stones.get(str(row["milestone_id"]), ""),
                "; ".join(titles[item] for item in row["depends_on"]), row["work_kind"] or "PERSON", row["description"],
                "; ".join(row["acceptance_criteria"]))])
    # The mark at the start makes spreadsheets read the file as UTF-8, which Chinese needs.
    return {"file_name": f"{_file_stem(project)}-tasks.csv", "content": "\ufeff" + out.getvalue()}


# --- import -----------------------------------------------------------------------------------------------------------
def read_file(document: dict[str, Any]) -> tuple[PlanFile, str]:
    """The checked file and its digest."""
    if len(json.dumps(document, ensure_ascii=False).encode()) > FILE_MAX_BYTES:
        raise WorkRefused("IMPORT_FILE_TOO_LARGE", 413)
    if document.get("schema_version") != SCHEMA:
        raise WorkRefused("IMPORT_SCHEMA_UNKNOWN", 422, detail=SCHEMA)
    try:
        parsed = PlanFile.model_validate(document)
    except ValidationError as exc:
        first = exc.errors()[0]  # the place and the kind of the first problem, never the value
        place = ".".join(str(part) for part in first["loc"])[:200]
        raise WorkRefused("IMPORT_FILE_INVALID", 422, detail=f"{place} ({first['type']})") from exc
    if sum(len(goal.tasks) for goal in parsed.goals) > TASKS_MAX:
        raise WorkRefused("IMPORT_TOO_MANY_TASKS", 422, detail=str(TASKS_MAX))
    _check_keys(parsed)
    return parsed, stable_hash(parsed.model_dump(mode="json"))


def _check_keys(document: PlanFile) -> None:
    """Each key once; a parent stands before its subtasks and in the same goal, and so does what a task waits for."""
    stones = [row.key for row in document.milestones]
    keys = [row.key for goal in document.goals for row in goal.tasks]
    if len(set(stones)) != len(stones) or len(set(keys)) != len(keys):
        raise WorkRefused("IMPORT_KEY_REPEATED", 422)
    for goal in document.goals:
        own, before = {row.key for row in goal.tasks}, set[str]()
        for row in goal.tasks:
            if (row.parent and row.parent not in before) or not set(row.depends_on) <= own or (
                    row.milestone and row.milestone not in stones):
                raise WorkRefused("IMPORT_KEY_UNKNOWN", 422, detail=row.key)
            before.add(row.key)


def _import_milestones(session: Session, project_id: str, document: PlanFile, key: str) -> tuple[dict[str, str], int]:
    """A live milestone with the same name is used again, with its own date."""
    live = {row["title"]: str(row["id"]) for row in planning.list_milestones(session, project_id)
            if row["archived_at"] is None}
    found: dict[str, str] = {}
    reused = 0
    for index, row in enumerate(document.milestones):
        title = row.title.strip()
        reused += title in live
        live.setdefault(title, "")
        if not live[title]:
            live[title] = planning.create_milestone(session, project_id, planning.MilestoneCreate(
                title=row.title, due_date=row.due_date, idempotency_key=f"import:{key}:m{index}"))
        found[row.key] = live[title]
    return found, reused


def _can_run(row: FileTask) -> bool:
    """Whether this installation has the kind of work and the file carries every input the kind needs."""
    kind = registry.work_kind(row.work_kind) if row.work_kind else None
    return kind is not None and all(row.work_inputs.get(field.name) for field in kind.inputs if field.required)


def _import_goal(session: Session, project_id: str, goal: FileGoal, stones: Mapping[str, str], key: str) -> str:
    made = goal_service.create_goal(session, project_id, goal_service.GoalCreate(
        objective=goal.objective, desired_outcomes=goal.desired_outcomes, success_criteria=goal.success_criteria,
        constraints=goal.constraints, idempotency_key=f"import:{key}")).root_id
    planning.schedule_goal(session, project_id, made, planning.GoalSchedule(
        start_date=goal.start_date, due_date=goal.due_date, expected_revision=0))
    ids: dict[str, str] = {}
    for row in goal.tasks:
        runs = _can_run(row)  # otherwise a person chooses the kind and its inputs again
        ids[row.key] = str(tasks.create_task(session, project_id, made, tasks.TaskCreate(
            title=row.title, description=row.description, acceptance_criteria=row.acceptance_criteria,
            work_kind=row.work_kind if runs else None, work_inputs=row.work_inputs if runs else {},
            parent_id=ids[row.parent] if row.parent else None, idempotency_key=f"import:{row.key}",
            planning=planning.TaskPlanning(start_date=row.start_date, due_date=row.due_date, priority=row.priority,
                                           milestone_id=stones[row.milestone] if row.milestone else None,
                                           owner_label=row.owner_label)))["id"])
    for row in goal.tasks:
        for needed in row.depends_on:
            tasks.add_dependency(session, project_id, made, ids[row.key], ids[needed])
    return made


def _run_import(session: Session, project_id: str, document: PlanFile, key: str) -> dict[str, Any]:
    require_live_project(session, project_id)
    found = rows(session, "SELECT classification FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": project_id})
    if not found:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    if not level_of(found[0]["classification"]).permits(level_of(document.project.classification)):
        raise WorkRefused("IMPORT_LOWERS_CLASSIFICATION")
    known = {goal.current["objective"] for goal in goal_service.list_goals(session, project_id) if not goal.closed}
    stones, reused = _import_milestones(session, project_id, document, key)
    entries = []
    for index, goal in enumerate(document.goals):
        try:
            made = _import_goal(session, project_id, goal, stones, f"{key}:g{index}")
        except WorkRefused as exc:
            raise WorkRefused(exc.code, exc.status, detail=f"{goal.objective[:80]}: {exc.detail}".rstrip(": ")) from exc
        entries.append({"goal_id": made, "objective": goal.objective, "tasks": len(goal.tasks),
                        "dependencies": sum(len(row.depends_on) for row in goal.tasks),
                        "tasks_without_kind": sum(bool(row.work_kind) and not _can_run(row) for row in goal.tasks),
                        "same_name_exists": goal.objective.strip() in known})
    return {"goals": entries, "milestones_new": len(document.milestones) - reused, "milestones_reused": reused,
            "left_out": document.left_out.model_dump()}


def preview_import(session: Session, project_id: str, payload: ImportPreview) -> dict[str, Any]:
    document, digest = read_file(payload.document)
    trial = session.begin_nested()
    try:
        found = _run_import(session, project_id, document, f"preview:{uuid4()}")
    finally:
        trial.rollback()
    return {**found, "goals": [{key: value for key, value in goal.items() if key != "goal_id"} for goal in found["goals"]],
            "digest": digest, "source_project": document.project.name}


def apply_import(session: Session, project_id: str, payload: ImportApply) -> dict[str, Any]:
    document, digest = read_file(payload.document)
    if digest != payload.expected_digest:
        raise WorkRefused("IMPORT_FILE_CHANGED_SINCE_PREVIEW")
    require_live_project(session, project_id)
    rows(session, "SELECT id FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": project_id})  # one at a time
    before = rows(session, "SELECT payload_json FROM control_sync_events WHERE project_id = CAST(:id AS uuid) "
                  "AND event_type = :event AND payload_json->>'idempotency_key' = :key LIMIT 1",
                  {"id": project_id, "event": IMPORTED, "key": payload.idempotency_key})
    if before:
        if before[0]["payload_json"]["digest"] != digest:
            raise WorkRefused("IMPORT_IDEMPOTENCY_CONTENT_CONFLICT")
        return {**before[0]["payload_json"]["result"], "replayed": True}
    result = _run_import(session, project_id, document, payload.idempotency_key)
    control_service.append_sync_event(session, project_id, IMPORTED, {
        "idempotency_key": payload.idempotency_key, "digest": digest, "result": result})
    return {**result, "replayed": False}
