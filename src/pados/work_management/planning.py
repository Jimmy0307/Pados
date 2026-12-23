# SPDX-License-Identifier: AGPL-3.0-only
"""Dates, priority, milestone and owner label: what a person plans, beside the state the server computes.

None of it changes a state, an order of execution or a plan: a due date starts nothing and a priority approves nothing.
Overdue is worked out from the due date and the state when it is shown (``overdue``) and is stored nowhere. The owner
label is free text; it names no account and gives no permission.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, Final, Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control.product_errors import require_uuid
from pados.work_management.common import (
    GoalLineage,
    WorkRefused,
    clean_text,
    load_goal,
    record,
    require_live_project,
    require_open,
    rows,
)

Priority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]
PRIORITY_ORDER: Final[Mapping[str, int]] = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
FIELDS = ("start_date", "due_date", "priority", "milestone_id", "owner_label")
OWNER_MAX, MILESTONE_TITLE_MAX, MILESTONES_MAX = 60, 140, 100
_YEARS = range(2000, 2101)


class TaskPlanning(BaseModel):
    start_date: date | None = None
    due_date: date | None = None
    priority: Priority = "NORMAL"
    milestone_id: str | None = None
    owner_label: str = Field(default="", max_length=1000)


class GoalSchedule(BaseModel):
    start_date: date | None = None
    due_date: date | None = None
    expected_revision: int = Field(ge=0)  # 0: this goal had no dates when it was read


class MilestoneText(BaseModel):
    title: str = Field(max_length=1000)
    due_date: date | None = None


class MilestoneCreate(MilestoneText):
    idempotency_key: str = Field(min_length=1, max_length=100)


class MilestoneEdit(MilestoneText):
    expected_revision: int = Field(gt=0)


class MilestoneArchive(BaseModel):
    archived: bool
    expected_revision: int = Field(gt=0)


def overdue(due: date | None, state: str, today: date) -> bool:
    return due is not None and due < today and state != "DONE"


def check_dates(start: date | None, due: date | None) -> None:
    if any(value is not None and value.year not in _YEARS for value in (start, due)):
        raise WorkRefused("PLANNING_DATE_INVALID", 422)
    if start is not None and due is not None and start > due:
        raise WorkRefused("PLANNING_DATES_REVERSED", 422)


def clean_planning(session: Session, project_id: str, planning: TaskPlanning, before: Mapping[str, Any]) -> dict[str, Any]:
    """The values to store. A milestone must be a live one of this project, unless the task already had it."""
    check_dates(planning.start_date, planning.due_date)
    milestone = require_uuid(planning.milestone_id) if planning.milestone_id else None
    if milestone is not None and milestone != before.get("milestone_id"):
        _milestone(session, project_id, milestone, live=True)
    return {"start_date": planning.start_date, "due_date": planning.due_date, "priority": planning.priority,
            "milestone_id": milestone,
            "owner_label": clean_text(planning.owner_label, limit=OWNER_MAX, code="PLANNING_OWNER_INVALID")}


def planning_of(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in FIELDS}


# --- goals ------------------------------------------------------------------------------------------------------------
_NO_SCHEDULE: Final[Mapping[str, Any]] = {"start_date": None, "due_date": None, "revision": 0}


def schedules(session: Session, goal_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """The dates of each goal; revision 0 when none were ever set."""
    found = rows(session, "SELECT project_goal_id::text AS id, start_date, due_date, revision FROM project_goal_schedules "
                 "WHERE project_goal_id = ANY(CAST(:ids AS uuid[]))", {"ids": list(goal_ids)}) if goal_ids else []
    known = {str(row["id"]): {key: row[key] for key in _NO_SCHEDULE} for row in found}
    return {goal_id: known.get(goal_id, dict(_NO_SCHEDULE)) for goal_id in goal_ids}


def schedule_goal(session: Session, project_id: str, goal_id: str, payload: GoalSchedule) -> None:
    goal: GoalLineage = load_goal(session, project_id, goal_id, lock=True)
    require_open(goal)
    check_dates(payload.start_date, payload.due_date)
    before = schedules(session, [goal.root_id])[goal.root_id]
    if before["revision"] != payload.expected_revision:
        raise WorkRefused("GOAL_SCHEDULE_CHANGED_SINCE_READ")
    after = {"start_date": payload.start_date, "due_date": payload.due_date}
    if after == {key: before[key] for key in after}:
        return
    session.execute(text(
        """
        INSERT INTO project_goal_schedules(project_goal_id, start_date, due_date) VALUES (CAST(:id AS uuid), :start, :due)
        ON CONFLICT (project_goal_id) DO UPDATE SET start_date = EXCLUDED.start_date, due_date = EXCLUDED.due_date,
          revision = project_goal_schedules.revision + 1, updated_at = now()
        """), {"id": goal.root_id, "start": payload.start_date, "due": payload.due_date})
    record(session, goal, "PROJECT_GOAL_SCHEDULED", {"before": {key: before[key] for key in after}, "after": after},
           f"goal-scheduled:{goal.root_id}:{before['revision']}")


# --- milestones -------------------------------------------------------------------------------------------------------
_MILESTONE = "SELECT id::text AS id, title, due_date, revision, archived_at FROM project_milestones "


def list_milestones(session: Session, project_id: str) -> list[dict[str, Any]]:
    """Archived ones too: a task that still names one must be able to show its title."""
    return rows(session, _MILESTONE + "WHERE project_id = CAST(:p AS uuid) ORDER BY due_date NULLS LAST, title, id",
                {"p": project_id})


def _milestone(session: Session, project_id: str, milestone_id: str, *, live: bool = False,
               revision: int | None = None) -> dict[str, Any]:
    found = rows(session, _MILESTONE + "WHERE id = CAST(:id AS uuid) AND project_id = CAST(:p AS uuid) FOR UPDATE",
                 {"id": require_uuid(milestone_id), "p": project_id})
    if not found or (live and found[0]["archived_at"] is not None):
        raise WorkRefused("MILESTONE_NOT_FOUND", 404)
    if revision is not None and int(found[0]["revision"]) != revision:
        raise WorkRefused("MILESTONE_CHANGED_SINCE_READ")
    return found[0]


def _clean_milestone(payload: MilestoneText) -> dict[str, Any]:
    check_dates(None, payload.due_date)
    return {"title": clean_text(payload.title, limit=MILESTONE_TITLE_MAX, code="MILESTONE_TITLE_INVALID", required=True),
            "due_date": payload.due_date}


def _note(session: Session, project_id: str, action: str, milestone_id: str, change: Mapping[str, Any]) -> None:
    control_service.append_sync_event(session, project_id, "PROJECT_MILESTONE_CHANGED", {
        "action": action, "milestone_id": milestone_id, **{key: str(value) for key, value in change.items()}})


def create_milestone(session: Session, project_id: str, payload: MilestoneCreate) -> str:
    _known_project(session, project_id)
    require_live_project(session, project_id)
    content = _clean_milestone(payload)
    replay = rows(session, "SELECT id::text AS id, title, due_date FROM project_milestones "
                  "WHERE project_id = CAST(:p AS uuid) AND idempotency_key = :key",
                  {"p": project_id, "key": payload.idempotency_key})
    if replay:
        if {"title": replay[0]["title"], "due_date": replay[0]["due_date"]} != content:
            raise WorkRefused("MILESTONE_IDEMPOTENCY_CONTENT_CONFLICT")
        return str(replay[0]["id"])
    if sum(row["archived_at"] is None for row in list_milestones(session, project_id)) >= MILESTONES_MAX:
        raise WorkRefused("MILESTONE_LIMIT_REACHED", detail=str(MILESTONES_MAX))
    made = rows(session, "INSERT INTO project_milestones(project_id, title, due_date, idempotency_key) "
                "VALUES (CAST(:p AS uuid), :title, :due_date, :key) RETURNING id::text AS id",
                {"p": project_id, "key": payload.idempotency_key, **content})[0]
    _note(session, project_id, "CREATED", str(made["id"]), content)
    return str(made["id"])


def _known_project(session: Session, project_id: str) -> None:
    if not rows(session, "SELECT 1 AS found FROM projects WHERE id = CAST(:id AS uuid)", {"id": project_id}):
        raise WorkRefused("PROJECT_NOT_FOUND", 404)


def edit_milestone(session: Session, project_id: str, milestone_id: str, payload: MilestoneEdit) -> None:
    require_live_project(session, project_id)
    row, content = _milestone(session, project_id, milestone_id, live=True, revision=payload.expected_revision), \
        _clean_milestone(payload)
    session.execute(text("UPDATE project_milestones SET title = :title, due_date = :due_date, revision = revision + 1, "
                         "updated_at = now() WHERE id = CAST(:id AS uuid)"), {"id": row["id"], **content})
    _note(session, project_id, "EDITED", row["id"], content)


def archive_milestone(session: Session, project_id: str, milestone_id: str, payload: MilestoneArchive) -> None:
    """Take a milestone out of the choices, or bring it back. Its tasks keep it, and keep their own dates."""
    require_live_project(session, project_id)
    row = _milestone(session, project_id, milestone_id, revision=payload.expected_revision)
    session.execute(text("UPDATE project_milestones SET archived_at = CASE WHEN :archived THEN now() END, "
                         "revision = revision + 1, updated_at = now() WHERE id = CAST(:id AS uuid)"),
                    {"id": row["id"], "archived": payload.archived})
    _note(session, project_id, "ARCHIVED" if payload.archived else "RESTORED", row["id"], {})
