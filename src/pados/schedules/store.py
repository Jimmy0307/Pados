# SPDX-License-Identifier: AGPL-3.0-only
"""What a person sets up: create, pause, resume and delete a schedule, and the views of the pages.

The request of a schedule is frozen when it is made: kind, title, text and the exact document versions. There is no
edit; another request is another schedule. With a document trigger the version of that one document is the only thing
that changes, and the approval names the new version.

While a schedule is paused nothing is due: times that pass are not counted as missed, and a version that is imported
does not trigger it afterwards. Deleting withdraws the request that still waits. The history stays.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control.product_errors import require_uuid
from pados.project_goal.repository import stable_hash
from pados.schedules.rules import RuleInvalid, TimeRule, make_rule, next_after, read_rule, upcoming
from pados.work_kinds import inputs, registry
from pados.work_kinds.contract import FieldKind, WorkKind
from pados.work_management import launch, request_runs
from pados.work_management.common import (
    ARCHIVED_PROJECT,
    WorkRefused,
    as_json,
    clean_text,
    require_live_project,
    rows,
)
from pados.work_management.tasks import InputBinder, bind_plain

SCHEDULES_MAX = 50  # of one project, not counting ended and deleted ones
HISTORY_SHOWN, HISTORY_MAX = 10, 200
UPCOMING = 3

_SELECT = """
    SELECT s.*, s.id::text AS id, s.project_id::text AS project_id, s.document_id::text AS document_id,
           p.name AS project_name, p.status AS project_status
    FROM work_schedules s JOIN projects p ON p.id = s.project_id"""
_RUNS = """
    SELECT * FROM (
      SELECT r.id::text AS id, r.schedule_id::text AS schedule_id, r.due_at, r.document_version, r.state, r.code, r.missed,
             r.request_id::text AS request_id, r.created_at, r.settled_at, l.id::text AS loop_id, l.status AS loop_status,
             r.state = 'ASKED' AND EXISTS (SELECT 1 FROM control_approvals a WHERE a.status = 'APPROVED'
               AND a.project_id = s.project_id AND a.subject_json->>'request_id' = r.request_id::text) AS approved,
             row_number() OVER (PARTITION BY r.schedule_id ORDER BY r.created_at DESC, r.id) AS place
      FROM work_schedule_runs r JOIN work_schedules s ON s.id = r.schedule_id
      LEFT JOIN LATERAL (SELECT id, status FROM task_loops WHERE request_id = r.request_id
                         ORDER BY created_at DESC, id DESC LIMIT 1) l ON true
      WHERE r.schedule_id = ANY(CAST(:ids AS uuid[]))) found
    WHERE place <= :most ORDER BY schedule_id, place"""

DocumentLookup = Callable[[str], Mapping[str, Any]]


class ScheduleCreate(BaseModel):
    title: str = Field(max_length=1000)
    text: str = Field(default="", max_length=10_000)
    work_kind: str = Field(max_length=40)
    inputs: dict[str, Any] = Field(default_factory=dict)
    trigger: Literal["TIME", "DOCUMENT"]
    repeat: str = Field(default="", max_length=20)
    at: str = Field(default="", max_length=5)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    on: date | None = None
    time_zone: str = Field(default="", max_length=80)
    document_id: str | None = Field(default=None, max_length=40)
    late: Literal["RUN_ONCE", "SKIP"] = "RUN_ONCE"
    wait_hours: int = Field(default=24, ge=1, le=720)
    ends_on: date | None = None
    max_requests: int | None = Field(default=None, ge=1, le=10_000)
    idempotency_key: str = Field(min_length=1, max_length=100)


class ScheduleRevision(BaseModel):
    expected_revision: int = Field(gt=0)


# --- create -----------------------------------------------------------------------------------------------------------
def _rule(payload: ScheduleCreate) -> TimeRule:
    try:
        return make_rule(payload.repeat, payload.at, payload.time_zone, weekdays=payload.weekdays, on=payload.on,
                         ends_on=payload.ends_on)
    except RuleInvalid as exc:
        raise WorkRefused(exc.code, 422) from None


def _kind(payload: ScheduleCreate, model_ready: bool | frozenset[str]) -> WorkKind:
    kind = registry.work_kind(payload.work_kind)
    if kind is None:
        raise WorkRefused("WORK_KIND_NOT_AVAILABLE", 422)
    if (refusal := registry.model_refusal(kind, model_ready)) is not None:
        raise WorkRefused(refusal)
    return kind


def _trigger(payload: ScheduleCreate, kind: WorkKind, chosen: Mapping[str, Any], lookup: DocumentLookup | None,
             now: datetime) -> dict[str, Any]:
    if payload.trigger == "TIME":
        if payload.document_id is not None:
            raise WorkRefused("SCHEDULE_TIME_INVALID", 422)
        rule = _rule(payload)
        first = next_after(rule, now)
        if first is None:
            raise WorkRefused("SCHEDULE_NEVER_DUE", 422)
        return {"time_rule": as_json(rule.view()), "next_run_at": first, "document_id": None, "document_title": None,
                "document_seen": None}
    if payload.document_id is None or lookup is None:
        raise WorkRefused("SCHEDULE_DOCUMENT_MISSING", 422)
    document = require_uuid(payload.document_id)
    fields = [field.name for field in kind.inputs if field.kind is FieldKind.DOCUMENTS]
    if fields and document not in {item["document_id"] for name in fields for item in chosen.get(name, [])}:
        raise WorkRefused("SCHEDULE_DOCUMENT_NOT_IN_REQUEST", 422)
    found = lookup(document)
    return {"time_rule": None, "next_run_at": None, "document_id": document, "document_title": found["title"],
            "document_seen": int(found["latest_version"]["ordinal"])}


_INSERT = text("""
    INSERT INTO work_schedules(project_id, title, body, work_kind, work_inputs, inputs_digest, trigger_kind, time_rule,
      document_id, document_title, document_seen, late_policy, wait_hours, ends_on, max_requests, next_run_at,
      content_hash, idempotency_key)
    VALUES (CAST(:project AS uuid), :title, :body, :kind, CAST(:inputs AS jsonb), :digest, :trigger,
      CAST(:time_rule AS jsonb), CAST(:document_id AS uuid), :document_title, :document_seen, :late, :wait_hours,
      :ends_on, :max_requests, :next_run_at, :hash, :key) RETURNING id::text""")


def create(session: Session, project_id: str, payload: ScheduleCreate, *, now: datetime, model_ready: bool | frozenset[str],
           bind: InputBinder | None, lookup: DocumentLookup | None) -> dict[str, Any]:
    require_live_project(session, project_id)
    if not rows(session, "SELECT id FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": project_id}):
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    content_hash = stable_hash(payload.model_dump(mode="json", exclude={"idempotency_key"}))
    replay = rows(session, "SELECT id::text AS id, content_hash FROM work_schedules WHERE project_id = "
                           "CAST(:project AS uuid) AND idempotency_key = :key",
                  {"project": project_id, "key": payload.idempotency_key})
    if replay:
        if replay[0]["content_hash"] != content_hash:
            raise WorkRefused("SCHEDULE_IDEMPOTENCY_CONTENT_CONFLICT")
        return view(session, str(replay[0]["id"]))
    _room(session, project_id)
    kind = _kind(payload, model_ready)
    title = clean_text(payload.title, limit=request_runs.TITLE_MAX, code="WORK_TITLE_INVALID", required=True)
    body = clean_text(payload.text, limit=request_runs.TEXT_MAX, code="WORK_TEXT_INVALID", lines=True)
    values = (bind or bind_plain)(kind, payload.inputs)
    made = session.execute(_INSERT, {
        **_trigger(payload, kind, values, lookup, now), "project": project_id, "title": title, "body": body,
        "kind": kind.kind_id, "inputs": as_json(values), "digest": inputs.digest(kind.kind_id, values),
        "trigger": payload.trigger, "late": payload.late, "wait_hours": payload.wait_hours, "ends_on": payload.ends_on,
        "max_requests": payload.max_requests, "hash": content_hash, "key": payload.idempotency_key}).scalar_one()
    _note(session, project_id, "SCHEDULE_CREATED", str(made))
    return view(session, str(made))


def _room(session: Session, project_id: str) -> None:
    held = rows(session, "SELECT count(*) AS n FROM work_schedules WHERE project_id = CAST(:p AS uuid) "
                         "AND status IN ('ACTIVE', 'PAUSED')", {"p": project_id})[0]["n"]
    if int(held) >= SCHEDULES_MAX:
        raise WorkRefused("SCHEDULE_LIMIT_REACHED", detail=str(SCHEDULES_MAX))


def _note(session: Session, project_id: str, event: str, schedule_id: str) -> None:
    control_service.append_sync_event(session, project_id, event, {"schedule_id": schedule_id})


# --- pause, resume, delete --------------------------------------------------------------------------------------------
def rule_of(row: Mapping[str, Any]) -> TimeRule:
    return read_rule(row["time_rule"], row["ends_on"])


def _held(session: Session, schedule_id: str, revision: int) -> dict[str, Any]:
    found = rows(session, _SELECT + " WHERE s.id = CAST(:id AS uuid) AND s.status <> 'DELETED' FOR UPDATE OF s",
                 {"id": require_uuid(schedule_id)})
    if not found:
        raise WorkRefused("SCHEDULE_NOT_FOUND", 404)
    if int(found[0]["revision"]) != revision:
        raise WorkRefused("SCHEDULE_CHANGED_SINCE_READ")
    return found[0]


def set_status(session: Session, schedule_id: str, status: str, code: str | None = None, *,
               next_run_at: datetime | None = None) -> None:
    session.execute(text("UPDATE work_schedules SET status = :status, status_code = :code, next_run_at = :next, "
                         "revision = revision + 1, updated_at = now() WHERE id = CAST(:id AS uuid)"),
                    {"id": schedule_id, "status": status, "code": code, "next": next_run_at})


def advance(session: Session, schedule_id: str, following: datetime | None) -> None:
    """The next time only. The person's page stays valid: what they decided has not changed."""
    session.execute(text("UPDATE work_schedules SET next_run_at = :next, updated_at = now() WHERE id = CAST(:id AS uuid)"),
                    {"id": schedule_id, "next": following})


def pause(session: Session, schedule_id: str, revision: int) -> dict[str, Any]:
    """Nothing new is asked. A request that already waits can still be answered."""
    row = _held(session, schedule_id, revision)
    if row["status"] != "ACTIVE":
        raise WorkRefused("SCHEDULE_NOT_ACTIVE")
    set_status(session, row["id"], "PAUSED")
    _note(session, row["project_id"], "SCHEDULE_PAUSED", row["id"])
    return view(session, row["id"])


def resume(session: Session, schedule_id: str, revision: int, *, now: datetime, lookup: DocumentLookup | None) -> dict[str, Any]:
    row = _held(session, schedule_id, revision)
    if row["status"] != "PAUSED":
        raise WorkRefused("SCHEDULE_NOT_PAUSED")
    require_live_project(session, row["project_id"])
    if row["trigger_kind"] == "DOCUMENT":
        if lookup is None:
            raise WorkRefused("KNOWLEDGE_NOT_CONFIGURED", 503)
        seen = int(lookup(row["document_id"])["latest_version"]["ordinal"])
        session.execute(text("UPDATE work_schedules SET document_seen = :seen WHERE id = CAST(:id AS uuid)"),
                        {"id": row["id"], "seen": seen})
        set_status(session, row["id"], "ACTIVE")
    else:
        following = next_after(rule_of(row), now)
        if following is None:
            raise WorkRefused("SCHEDULE_NEVER_DUE")
        set_status(session, row["id"], "ACTIVE", next_run_at=following)
    _note(session, row["project_id"], "SCHEDULE_RESUMED", row["id"])
    return view(session, row["id"])


def close_request(session: Session, request_id: str, *, reason: str, key: str) -> bool:
    """Withdraw a request that nobody answered. False when the person was faster."""
    approval = request_runs.view(session, request_id)["approval"]
    if approval is None or approval["status"] not in {"PENDING", "APPROVED"}:
        return True
    try:
        with session.begin_nested():
            control_service.revoke_approval(session, approval["id"], version=int(approval["version"]), reason=reason,
                                            idempotency_key=key)
    except ValueError:
        return False
    return True


def delete(session: Session, schedule_id: str, revision: int, *, now: datetime) -> dict[str, Any]:
    row = _held(session, schedule_id, revision)
    waiting = rows(session, "SELECT id::text AS id, request_id::text AS request_id FROM work_schedule_runs WHERE "
                            "schedule_id = CAST(:id AS uuid) AND state = 'ASKED' FOR UPDATE", {"id": row["id"]})
    for run in waiting:
        started = request_runs.view(session, run["request_id"])["loop_id"] if run["request_id"] else None
        if run["request_id"] and not started and not close_request(
                session, run["request_id"], reason="the schedule was deleted", key=f"schedule-deleted:{run['id']}"):
            raise WorkRefused("SCHEDULE_CHANGED_SINCE_READ")
        settle_run(session, run["id"], "STARTED" if started else "WITHDRAWN", now=now)
    set_status(session, row["id"], "DELETED")
    _note(session, row["project_id"], "SCHEDULE_DELETED", row["id"])
    return {"id": row["id"], "status": "DELETED"}


def settle_run(session: Session, run_id: str, state: str, *, now: datetime, code: str | None = None) -> None:
    session.execute(text("UPDATE work_schedule_runs SET state = :state, code = :code, settled_at = :now "
                         "WHERE id = CAST(:id AS uuid) AND state = 'ASKED'"),
                    {"id": run_id, "state": state, "code": code, "now": now})


# --- views ------------------------------------------------------------------------------------------------------------
def _run_view(run: Mapping[str, Any], wait_hours: int) -> dict[str, Any]:
    keep = ("id", "due_at", "document_version", "state", "code", "missed", "request_id", "created_at", "settled_at",
            "loop_id", "loop_status", "approved")
    return {**{key: run[key] for key in keep},
            "expires_at": run["created_at"] + timedelta(hours=wait_hours) if run["state"] == "ASKED" else None}


def _view(row: Mapping[str, Any], history: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    kind = registry.work_kind(str(row["work_kind"]))
    keep = ("id", "project_id", "project_name", "title", "work_kind", "status", "status_code", "revision", "document_id",
            "document_title", "document_seen", "wait_hours", "ends_on", "max_requests", "asked", "next_run_at",
            "created_at")
    step = {"work_kind": row["work_kind"], "inputs": row["work_inputs"]}
    active = row["status"] == "ACTIVE" and row["trigger_kind"] == "TIME"
    left = None if row["max_requests"] is None else int(row["max_requests"]) - int(row["asked"])
    count = UPCOMING if left is None else min(UPCOMING, max(0, left))
    return {**{key: row[key] for key in keep}, "text": row["body"], "trigger": row["trigger_kind"], "late": row["late_policy"],
            "rule": row["time_rule"], "project_archived": row["project_status"] == ARCHIVED_PROJECT,
            "kind_label": None if kind is None else {"zh": kind.label.zh, "en": kind.label.en},
            "input_lines": [] if kind is None else launch.input_lines(step),
            "upcoming": upcoming(rule_of(row), row["next_run_at"], count) if active else [],
            "history": [_run_view(run, int(row["wait_hours"])) for run in history]}


def _views(session: Session, found: list[dict[str, Any]], most: int) -> list[dict[str, Any]]:
    history: dict[str, list[dict[str, Any]]] = {str(row["id"]): [] for row in found}
    if found:
        for run in rows(session, _RUNS, {"ids": list(history), "most": most}):
            history[str(run["schedule_id"])].append(run)
    return [_view(row, history[str(row["id"])]) for row in found]


def view(session: Session, schedule_id: str, *, most: int = HISTORY_MAX) -> dict[str, Any]:
    found = rows(session, _SELECT + " WHERE s.id = CAST(:id AS uuid) AND s.status <> 'DELETED'",
                 {"id": require_uuid(schedule_id)})
    if not found:
        raise WorkRefused("SCHEDULE_NOT_FOUND", 404)
    return _views(session, found, most)[0]


def list_schedules(session: Session, project_id: str | None) -> list[dict[str, Any]]:
    """The ones that can still ask first, by their next time."""
    found = rows(session, _SELECT + """
        WHERE s.status <> 'DELETED' AND (CAST(:project AS uuid) IS NULL OR s.project_id = CAST(:project AS uuid))
        ORDER BY array_position(ARRAY['ACTIVE', 'PAUSED', 'ENDED'], s.status), s.next_run_at NULLS LAST,
          s.created_at DESC, s.id LIMIT 200""", {"project": project_id})
    return _views(session, found, HISTORY_SHOWN)


def utc_now() -> datetime:
    return datetime.now(UTC)
