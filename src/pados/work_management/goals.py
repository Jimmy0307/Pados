# SPDX-License-Identifier: AGPL-3.0-only
"""Goals a person edits: create, edit, confirm, withdraw, on top of the P6.11 ``ProjectGoalService``.

A draft goal is edited in place; ``content_hash`` is the concurrency token, so an edit made on an older text is
refused instead of overwriting. A confirmed goal is never changed: editing it writes a new draft version that names
the one it replaces, and only confirming the new version retires the old one. Every change keeps the text before and
after in ``project_goal_events``.

Confirming is the person's own act on their own goal. It is recorded as a control approval (requested and decided in
one step, bound to the goal's content hash) and allows planning only: running work needs the plan's own WORK_ROUTE
approval, and accepting a result needs the Remote step-up.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.project_goal import repository
from pados.project_goal.engine import assert_goal_transition
from pados.project_goal.schemas import GoalStatus, ProjectGoalCreate
from pados.project_goal.service import ProjectGoalService
from pados.work_management.common import (
    GOVERNED,
    GoalLineage,
    WorkRefused,
    as_json,
    clean_list,
    clean_text,
    load_goal,
    record,
    require_live_project,
    require_open,
    rows,
)
from pados.work_management.plan_records import close_plan

GOALS_MAX = 200
_EDITED = ("objective", "desired_outcomes", "success_criteria", "constraints")


class GoalText(BaseModel):
    """Lengths are checked by the service, so a refusal carries a closed code."""

    objective: str = Field(max_length=10_000)
    desired_outcomes: list[str] = Field(max_length=100)
    success_criteria: list[str] = Field(max_length=100)
    constraints: list[str] = Field(default_factory=list, max_length=100)


class GoalCreate(GoalText):
    idempotency_key: str = Field(min_length=1, max_length=100)


class GoalEdit(GoalText):
    expected_hash: str = Field(min_length=64, max_length=64)


class GoalConfirm(BaseModel):
    expected_hash: str = Field(min_length=64, max_length=64)


def _clean(payload: GoalText) -> dict[str, Any]:
    return {
        "objective": clean_text(payload.objective, limit=500, code="GOAL_OBJECTIVE_INVALID", required=True),
        "desired_outcomes": clean_list(payload.desired_outcomes, limit=300, code="GOAL_OUTCOMES_INVALID",
                                       required=True),
        "success_criteria": clean_list(payload.success_criteria, limit=300, code="GOAL_CRITERIA_INVALID",
                                       required=True),
        "constraints": clean_list(payload.constraints, limit=300, code="GOAL_CONSTRAINTS_INVALID"),
    }


def _text_of(row: dict[str, Any]) -> dict[str, Any]:
    return {"objective": row["objective"], "desired_outcomes": list(row["desired_outcomes"]),
            "success_criteria": list(row["success_criteria"]), "constraints": list(row["constraints_json"])}


def goal_view(goal: GoalLineage) -> dict[str, Any]:
    current, governed = goal.current, goal.governed
    return {
        "id": goal.root_id, "project_id": goal.project_id, "version_id": str(current["id"]),
        "version": goal.number_of(str(current["id"])), "status": current["status"], "content_hash": current["content_hash"],
        "closed": goal.closed, "created_at": goal.versions[0]["created_at"], "confirmed_at": current["approved_at"],
        "confirmed_version": goal.number_of(str(governed["id"])) if governed else None, **_text_of(current),
        "versions": [{"id": str(row["id"]), "version": goal.number_of(str(row["id"])), "status": row["status"],
                      "created_at": row["created_at"], "confirmed_at": row["approved_at"], **_text_of(row)}
                     for row in goal.versions],
    }


def list_goals(session: Session, project_id: str) -> list[GoalLineage]:
    """Newest goal first; the versions of one goal are one entry."""
    found = rows(session, "SELECT * FROM project_goals WHERE project_id = CAST(:id AS uuid) ORDER BY version",
                 {"id": project_id})
    root_of: dict[str, str] = {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in found:
        before = str(row["supersedes_goal_id"]) if row["supersedes_goal_id"] else None
        root = root_of.get(before, str(row["id"])) if before else str(row["id"])
        root_of[str(row["id"])] = root
        groups.setdefault(root, []).append(row)
    lineages = [GoalLineage(project_id=project_id, versions=tuple(items)) for items in groups.values()]
    return list(reversed(lineages))[:GOALS_MAX]


def _insert(session: Session, project_id: str, content: dict[str, Any], key: str,
            supersedes: str | None) -> dict[str, Any]:
    payload = ProjectGoalCreate(project_id=project_id, **content, idempotency_key=key)
    row = ProjectGoalService().create(session, payload, supersedes_goal_id=supersedes)
    if _text_of(row) != content:  # the insert answers a repeated key with the stored row
        raise WorkRefused("GOAL_IDEMPOTENCY_CONTENT_CONFLICT")
    return row


def create_goal(session: Session, project_id: str, payload: GoalCreate) -> GoalLineage:
    content = _clean(payload)
    require_live_project(session, project_id)
    known = session.execute(text("SELECT id FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                            {"id": project_id}).first()
    if known is None:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    row = _insert(session, project_id, content, payload.idempotency_key, None)
    return load_goal(session, project_id, str(row["id"]))


def _expect(goal: GoalLineage, expected_hash: str) -> None:
    if goal.current["content_hash"] != expected_hash:
        raise WorkRefused("GOAL_CHANGED_SINCE_READ")


def edit_goal(session: Session, project_id: str, goal_id: str, payload: GoalEdit) -> GoalLineage:
    goal = load_goal(session, project_id, goal_id, lock=True)
    require_open(goal)
    _expect(goal, payload.expected_hash)
    content, current = _clean(payload), goal.current
    before = _text_of(current)
    if content == before:
        return goal
    if current["status"] in GOVERNED:
        session.execute(text("SELECT id FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE"), {"id": project_id})
        _insert(session, project_id, content, f"goal-version:{current['id']}:{len(goal.versions)}",
                str(current["id"]))
        event = "PROJECT_GOAL_VERSION_DRAFTED"
    else:
        event = "PROJECT_GOAL_EDITED"
        stored = ProjectGoalCreate(project_id=project_id, **content, idempotency_key="content")
        # The hash also covers the edit it came from: going back to an earlier text is still a new revision.
        digest = repository.stable_hash({"content": stored.model_dump(mode="json", exclude={"idempotency_key"}),
                                         "after": current["content_hash"]})
        session.execute(text(
            """
            UPDATE project_goals SET objective = :objective, desired_outcomes = CAST(:outcomes AS jsonb),
              success_criteria = CAST(:criteria AS jsonb), constraints_json = CAST(:constraints AS jsonb),
              content_hash = :digest
            WHERE id = CAST(:id AS uuid) AND status = 'DRAFT'
            """), {"id": str(current["id"]), "objective": content["objective"], "digest": digest,
                   "outcomes": as_json(content["desired_outcomes"]), "criteria": as_json(content["success_criteria"]),
                   "constraints": as_json(content["constraints"])})
    record(session, goal, event, {"version": goal.number_of(str(current["id"])), "before": before, "after": content},
           f"goal-edit:{current['id']}:{payload.expected_hash}")
    return load_goal(session, project_id, goal_id)


def _confirmation(session: Session, goal: GoalLineage) -> str:
    current = goal.current
    key = f"goal-confirm:{current['id']}:{str(current['content_hash'])[:16]}"
    approval = control_service.create_approval(session, {
        "project_id": goal.project_id, "proposal_summary": f"Confirm goal: {current['objective']}"[:4000],
        "proposal_hash": current["content_hash"], "idempotency_key": key})
    decided = control_service.decide_approval(session, str(approval["id"]), version=int(str(approval["version"])),
                                              status="APPROVED", reason="", idempotency_key=key)
    return str(decided["id"])


def confirm_goal(session: Session, project_id: str, goal_id: str, expected_hash: str) -> GoalLineage:
    """The person confirms the text they saw; an older confirmed version and its plans retire."""
    goal = load_goal(session, project_id, goal_id, lock=True)
    _expect(goal, expected_hash)
    current, previous = goal.current, goal.governed
    if current["status"] in GOVERNED:
        return goal
    if current["status"] != "DRAFT":
        raise WorkRefused("GOAL_IS_CLOSED")
    if previous is not None:
        _refuse_running(session, goal)
        _retire(session, goal, previous, "SUPERSEDED")
    ProjectGoalService().approve(session, str(current["id"]), project_id=project_id,
                                 approval_id=_confirmation(session, goal),
                                 idempotency_key=f"goal-confirmed:{current['id']}")
    record(session, goal, "PROJECT_GOAL_CONFIRMED", {"version": goal.number_of(str(current["id"]))},
           f"goal-confirmed-root:{current['id']}")
    return load_goal(session, project_id, goal_id)


def _refuse_running(session: Session, goal: GoalLineage) -> None:
    active = rows(session, """
        SELECT l.id::text AS id FROM project_plans p
        JOIN task_loops l ON l.request_id::text = p.task_graph->>'request_id'
        WHERE p.project_goal_id = ANY(CAST(:goals AS uuid[]))
          AND l.status NOT IN ('COMPLETED','PARTIALLY_COMPLETED','FAILED_TERMINAL','CANCELLED','TIMED_OUT')""",
                  {"goals": [str(row["id"]) for row in goal.versions]})
    if active:
        raise WorkRefused("GOAL_HAS_ACTIVE_RUN", detail=active[0]["id"])


def _retire(session: Session, goal: GoalLineage, version: dict[str, Any], status: str) -> None:
    """Close one version and its open plans; an open plan approval is withdrawn with them."""
    plans = rows(session, "SELECT * FROM project_plans WHERE project_goal_id = CAST(:id AS uuid) "
                          "AND status IN ('DRAFT','PENDING_APPROVAL','APPROVED','ACTIVE')", {"id": str(version["id"])})
    for plan in plans:
        close_plan(session, goal, plan, "SUPERSEDED" if plan["status"] in GOVERNED else "CANCELLED")
    assert_goal_transition(GoalStatus(str(version["status"])), GoalStatus(status))
    repository.transition(session, "project_goals", str(version["id"]), str(version["status"]), status)


def archive_goal(session: Session, project_id: str, goal_id: str, expected_hash: str) -> GoalLineage:
    """Withdraw a goal. A draft version of a confirmed goal is withdrawn alone; the confirmed text stays in force."""
    goal = load_goal(session, project_id, goal_id, lock=True)
    _expect(goal, expected_hash)
    current = goal.current
    if goal.closed:
        return goal
    if current["status"] in GOVERNED:
        _refuse_running(session, goal)
    _retire(session, goal, current, "CANCELLED")
    record(session, goal, "PROJECT_GOAL_ARCHIVED", {"version": goal.number_of(str(current["id"]))},
           f"goal-archived:{current['id']}")
    return load_goal(session, project_id, goal_id)


def goal_history(session: Session, goal: GoalLineage, *, limit: int = 100) -> list[dict[str, Any]]:
    """Newest first, over all versions."""
    return rows(session, """
        SELECT sequence_number, event_type, payload_json AS payload, event_time FROM project_goal_events
        WHERE project_goal_id = ANY(CAST(:goals AS uuid[])) ORDER BY sequence_number DESC LIMIT :limit""",
                {"goals": [str(row["id"]) for row in goal.versions], "limit": limit})
