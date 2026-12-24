# SPDX-License-Identifier: AGPL-3.0-only
"""One work request from words to run, kept on the server: ask, approve, start, and come back to it at any time.

The plan of a single request is one step and follows from the stored request alone, so no page has to remember it:

``ask``      stores the request with its kind and frozen inputs and asks for the WORK_ROUTE approval;
``view``     says where the request stands and what can be done next, for any page that knows its id;
``propose``  asks for a new approval when the last one expired, was refused or withdrawn. It never approves;
``start``    needs an approval in force. It makes the task goal, plan and loop once; asked again, it answers with the
             loop that exists. Two pages that start at the same moment get the same loop (the request row is locked).

A task sent from the Remote console names no kind: it is a DRAFT (``remote_drafts``). ``ask`` with its id completes it.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control import work_request_capture
from pados.control.product_errors import require_uuid
from pados.control.schemas import WorkRequestCreate
from pados.loop import service as loop_service
from pados.remote.phone_text import one_line
from pados.work_kinds import inputs, registry
from pados.work_kinds.contract import Runs
from pados.work_kinds.pictures import ProjectPictures
from pados.work_kinds.project_checks import RegisteredChecks
from pados.work_management import launch, remote_drafts
from pados.work_management.common import WorkRefused, clean_text, rows
from pados.work_management.tasks import InputBinder, bind_plain

TITLE_MAX, TEXT_MAX = 300, 1600
SUMMARY_MAX = 4000  # as ``control.schemas`` has it for an approval
_OPEN = {"PENDING": "WAITING_APPROVAL", "APPROVED": "APPROVED"}
_REQUEST = """
    SELECT r.id::text AS id, r.project_id::text AS project_id, p.name AS project_name, r.title, r.body, r.status,
           r.created_at, r.idempotency_key,
           (SELECT g.project_goal_id::text FROM project_plans g WHERE g.task_graph->>'request_id' = r.id::text LIMIT 1) AS goal_id
    FROM control_work_requests r JOIN projects p ON p.id = r.project_id WHERE r.id = CAST(:id AS uuid)"""
_APPROVAL = """
    SELECT id::text AS id, status, version, expires_at, created_at, proposal_summary,
           consumed_by_loop_id IS NOT NULL AS used, (expires_at IS NOT NULL AND expires_at <= now()) AS expired
    FROM control_approvals WHERE project_id = CAST(:project AS uuid) AND subject_kind = 'WORK_ROUTE'
      AND subject_json->>'request_id' = :id ORDER BY (status IN ('PENDING','APPROVED')) DESC,
      created_at DESC, id DESC LIMIT 1"""
_LOOP = """
    SELECT id::text AS id, status FROM task_loops WHERE request_id = CAST(:id AS uuid)
    ORDER BY created_at DESC, id DESC LIMIT 1"""


# A request that a schedule or a research campaign made counts there. Once it is closed it stays closed: asked for again
# from here, it would pass the limit of one open request, or the budget of steps.
_CLOSED_ELSEWHERE = """
    SELECT CASE WHEN EXISTS (SELECT 1 FROM work_schedule_runs WHERE request_id = CAST(:id AS uuid))
                  THEN 'REQUEST_BELONGS_TO_A_SCHEDULE'
                WHEN EXISTS (SELECT 1 FROM project_goal_events WHERE project_id = CAST(:project AS uuid)
                             AND event_type = 'RESEARCH_STEP_ASKED' AND payload_json->>'request_id' = CAST(:id AS text))
                  THEN 'REQUEST_BELONGS_TO_RESEARCH' END AS code"""

_SHORTENED = "\n... (shortened; every value is on the page of the request)"


class WorkAsk(BaseModel):
    title: str = Field(max_length=1000)
    text: str = Field(default="", max_length=10_000)
    work_kind: str = Field(max_length=40)
    inputs: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=100)
    draft_id: str | None = Field(default=None, max_length=36)  # the task from the phone that this completes


def kind_id(body: Mapping[str, Any]) -> str | None:
    """The stored kind; a request from before kinds existed names only its capability."""
    steps = body.get("work", {}).get("steps", {}) if isinstance(body.get("work"), dict) else {}
    if steps:
        return str(steps["1"]["kind"]) if set(steps) == {"1"} else None
    return {"RUN_STATIC_ANALYSIS": registry.CHECK, "SUMMARIZE": registry.SUMMARY}.get(
        str(body.get("requested_capability")))


def _parsed(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        body = json.loads(str(row["body"]))
    except ValueError:
        body = None
    return body if isinstance(body, dict) and isinstance(body.get("task_envelope"), dict) else {}


def _step(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The one step the stored request stands for; None when it does not name one kind of work."""
    body = _parsed(row)
    found = kind_id(body) if body and row["goal_id"] is None else None
    if found is None or registry.work_kind(found) is None:
        return None
    frozen = inputs.frozen_step(str(row["body"]), 1)
    return {"sequence": 1, "title": str(row["title"]), "description": str(body.get("request_text") or "")[:2000],
            "work_kind": found, "inputs": frozen["values"] if frozen else {}, "depends_on": []}


def _read(session: Session, request_id: str, *, lock: bool = False) -> dict[str, Any]:
    found = rows(session, _REQUEST + (" FOR UPDATE OF r" if lock else ""), {"id": require_uuid(request_id)})
    if not found:
        raise WorkRefused("WORK_REQUEST_NOT_FOUND", 404)
    return found[0]


def _runnable(row: Mapping[str, Any]) -> dict[str, Any]:
    step = _step(row)
    if step is None:
        raise WorkRefused("WORK_REQUEST_BELONGS_TO_A_GOAL" if row["goal_id"] else "WORK_REQUEST_HAS_NO_PLAN")
    return step


def _latest(session: Session, sql: str, row: Mapping[str, Any]) -> dict[str, Any] | None:
    found = rows(session, sql, {"id": row["id"], "project": row["project_id"]})
    return found[0] if found else None


def _state(step: Mapping[str, Any] | None, approval: Mapping[str, Any] | None, loop: Mapping[str, Any] | None,
           remote: Mapping[str, Any] | None = None) -> str:
    if loop is not None:
        return "STARTED"
    if remote is not None:
        return "DISMISSED" if remote["dismissed"] else "DRAFT"
    if step is None:
        return "NOT_RUNNABLE"
    if approval is None:
        return "NO_APPROVAL"
    if approval["status"] in _OPEN and approval["expired"]:
        return "APPROVAL_EXPIRED"
    return _OPEN.get(str(approval["status"]), "REFUSED")


def _remote(session: Session, row: Mapping[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    """The words and the draft facts of a task sent from the Remote console."""
    intent = remote_drafts.intent_of(_parsed(row))
    if intent is None:
        return None, None
    child = remote_drafts.newest(session, str(row["project_id"]), str(row["id"]))
    return remote_drafts.words_of(intent), remote_drafts.view(intent, row, child["id"] if child else None)


def view(session: Session, request_id: str) -> dict[str, Any]:
    row = _read(session, request_id)
    step, approval, loop = _step(row), _latest(session, _APPROVAL, row), _latest(session, _LOOP, row)
    words, remote = _remote(session, row)
    kind = registry.work_kind(step["work_kind"]) if step else None
    return {
        "id": row["id"], "project_id": row["project_id"], "project_name": row["project_name"], "goal_id": row["goal_id"],
        "title": row["title"] if remote is None else one_line(str(row["title"])),
        "text": _parsed(row).get("request_text") if remote is None else words, "created_at": row["created_at"],
        "state": _state(step, approval, loop, remote), "remote": remote,
        "draft_id": remote_drafts.draft_of(str(row["idempotency_key"])),
        "step": None if step is None or kind is None else {
            "work_kind": step["work_kind"], "command_id": registry.command_id(kind), "inputs": step["inputs"],
            "input_lines": launch.input_lines(step, complete=True), "draft": kind.runs is Runs.LOCAL_MODEL},
        "approval": None if approval is None else {
            key: approval[key] for key in ("id", "status", "version", "expires_at", "proposal_summary")},
        "loop_id": loop["id"] if loop else None, "loop_status": loop["status"] if loop else None}


def _summary(step: Mapping[str, Any], room: int) -> str:
    kind = launch.kind_of(step)
    source = "Local AI model drafts text" if kind.runs is Runs.LOCAL_MODEL else "Deterministic, no AI"
    lines = [f"{kind.label.en} ({source}): {step['title']}", *launch.input_lines(step),
             "The step only reads; if it fails it runs at most once more."]
    digest, text = f"\ninputs sha256 {inputs.digest(kind.kind_id, step['inputs'])}", "\n".join(lines)
    if len(text) + len(digest) > room:
        text = text[:room - len(digest) - len(_SHORTENED)] + _SHORTENED
    return text + digest


def _approve_request(session: Session, row: Mapping[str, Any], step: Mapping[str, Any], key: str,
                     settings: Any, note: str = "") -> None:
    """The text a person approves: the note of who asks, the step with its digest, the quoted words of the phone and, at
    the very end, the lines that name other computers. Only free text is cut; no free text can be the last line."""
    devices = launch.device_notice(session, settings, str(row["project_id"]), str(row["id"]), [step])
    draft_id = remote_drafts.draft_of(str(row["idempotency_key"]))
    limit = SUMMARY_MAX - len(devices)
    room = limit - (remote_drafts.NOTE_ROOM + 1 if draft_id else 0) - (len(note) + 1 if note else 0)
    own = "\n".join(filter(None, (note, _summary(step, room))))
    phone = remote_drafts.note_of(_read(session, draft_id), limit - len(own) - 1) if draft_id else ""
    control_service.create_approval(session, {
        "project_id": row["project_id"], "proposal_summary": "\n".join(filter(None, (own, phone))) + devices,
        "proposal_hash": None, "idempotency_key": key, "subject": launch.subject(str(row["project_id"]), str(row["id"]), [step])})


def _lock_current(session: Session, request_id: str) -> dict[str, Any]:
    """The locked request. One that completes a draft is refused when a later one took its place; the draft is locked
    first, in the order of ``ask``, so the two can not pass each other."""
    draft_id = remote_drafts.draft_of(str(_read(session, request_id)["idempotency_key"]))
    if draft_id:
        draft = _read(session, draft_id, lock=True)
        newest = remote_drafts.newest(session, draft["project_id"], draft["id"])
        if newest is not None and newest["id"] != str(request_id):
            raise WorkRefused("REQUEST_SUPERSEDED", detail=str(newest["id"]))
    return _read(session, request_id, lock=True)


def _origin(session: Session, project_id: str, payload: WorkAsk) -> remote_drafts.Origin:
    """The request completes a draft: once, unless the request made from it led nowhere."""
    if not payload.draft_id:
        return remote_drafts.Origin(payload.idempotency_key)
    draft = _read(session, str(payload.draft_id), lock=True)
    found = remote_drafts.origin(draft, require_uuid(project_id), payload.idempotency_key)
    child = remote_drafts.newest(session, draft["project_id"], draft["id"])
    if _latest(session, _LOOP, draft) is not None:
        raise WorkRefused("DRAFT_ALREADY_CONTINUED")
    if child is not None and child["idempotency_key"] != found.key and not remote_drafts.led_nowhere(
            view(session, child["id"])):
        raise WorkRefused("DRAFT_ALREADY_CONTINUED", detail=str(child["id"]))
    return found


def dismiss(session: Session, request_id: str) -> dict[str, Any]:
    """Only a draft from the phone can be put aside; a request with an approval is refused at that approval."""
    row = _read(session, request_id, lock=True)
    found = view(session, row["id"])
    if found["state"] != "DISMISSED":
        if found["approval"] is not None or found["loop_id"] is not None:
            raise WorkRefused("DRAFT_ALREADY_CONTINUED")
        remote_drafts.dismiss(session, row)
    return view(session, row["id"])


def ask(session: Session, project_id: str, payload: WorkAsk, *, scope_version: int | None, model_ready: bool | frozenset[str],
        bind: InputBinder | None, settings: Any = None, note: str = "", stays_here: bool = False) -> dict[str, Any]:
    """``note``: a line for the approval that says who asks, when it is not the person at the page. ``stays_here``: the
    approval names no other computer, so no device gets the work whatever the project's rule says."""
    kind = registry.work_kind(payload.work_kind)
    if kind is None:
        raise WorkRefused("WORK_KIND_NOT_AVAILABLE", 422)
    if (refusal := registry.model_refusal(kind, model_ready)) is not None:
        raise WorkRefused(refusal)
    title = clean_text(payload.title, limit=TITLE_MAX, code="WORK_TITLE_INVALID", required=True)
    text = clean_text(payload.text, limit=TEXT_MAX, code="WORK_TEXT_INVALID", lines=True) or title
    step = {"sequence": 1, "title": title, "description": text, "work_kind": kind.kind_id,
            "inputs": (bind or bind_plain)(kind, payload.inputs), "depends_on": []}
    [step] = launch.fixed(session, require_uuid(project_id), [step])
    origin = _origin(session, project_id, payload)
    request = work_request_capture.create_captured_work_request(session, WorkRequestCreate(
        project_id=require_uuid(project_id), title=title, body=text, idempotency_key=origin.key,
        requested_capability=launch.main_capability([step])), scope_version=scope_version, now=datetime.now(UTC),
        work=launch.frozen_work([step], text=text), priority=origin.priority, deadline=origin.deadline)
    row = _read(session, str(request["id"]), lock=True)
    if _latest(session, _APPROVAL, row) is None:
        _approve_request(session, row, _runnable(row), f"work-request:{row['id']}", None if stays_here else settings, note)
    return view(session, row["id"])


def _again(session: Session, row: Mapping[str, Any], state: str, settings: Any) -> None:
    """A new approval request; one that expired is closed first, so only one is ever open."""
    step = _runnable(row)
    if launch.fixed(session, str(row["project_id"]), [step]) != [step]:
        raise WorkRefused("PROJECT_CHECK_CHANGED")  # an approval of it could never run
    approval = _latest(session, _APPROVAL, row)
    if state == "APPROVAL_EXPIRED" and approval is not None:
        control_service.revoke_approval(session, approval["id"], version=int(approval["version"]),
                                        reason="expired; asked again", idempotency_key=f"asked-again:{approval['id']}")
    _approve_request(session, row, step, f"work-request:{row['id']}:{uuid4()}", settings)


def propose(session: Session, request_id: str, *, settings: Any = None) -> dict[str, Any]:
    row = _lock_current(session, request_id)
    state = str(view(session, row["id"])["state"])
    _runnable(row)
    if state in {"NO_APPROVAL", "APPROVAL_EXPIRED", "REFUSED"}:
        belongs = _latest(session, _CLOSED_ELSEWHERE, row)
        if belongs is not None and belongs["code"]:
            raise WorkRefused(str(belongs["code"]))
        _again(session, row, state, settings)
    return view(session, row["id"])


def start(session: Session, request_id: str, *, settings: Any) -> dict[str, Any]:
    row = _lock_current(session, request_id)
    found = view(session, row["id"])
    if found["state"] == "STARTED":
        if found["loop_status"] == "READY":  # made, and its page closed before the start
            loop_service.start_loop(session, str(found["loop_id"]), owner_instance=launch.OWNER)
        return view(session, row["id"])
    step = _runnable(row)
    if found["state"] != "APPROVED":
        raise WorkRefused("APPROVAL_EXPIRED" if found["state"] == "APPROVAL_EXPIRED" else "PLAN_NOT_APPROVED")
    approval_id = str(found["approval"]["id"])
    kind = launch.kind_of(step)
    launch.launch(session, launch.Launch(
        project_id=row["project_id"], request_id=row["id"], approval_id=approval_id,
        objective=f"{step['title']}: {step['description']}"[:1000],
        criteria=(f"{kind.label.en}: the step reports that it is complete" if kind.runs is not Runs.LOCAL_MODEL
                  else "a draft by the authorized local model exists",
                  "an execution receipt with artifact digests exists"),
        steps=(step,), key=f"work-request:{approval_id}"), settings)
    return view(session, row["id"])


def binder(project_id: str, *, level: Callable[[], Any], reader: inputs.DocumentReader,
           checks: RegisteredChecks | None = None, pictures: Callable[[], ProjectPictures] | None = None) -> InputBinder:
    def _bind(kind: Any, raw: Mapping[str, Any]) -> dict[str, Any]:
        return inputs.bind(kind, raw, project_id=project_id, level=level, reader=reader, checks=checks, pictures=pictures)

    return _bind
