# SPDX-License-Identifier: AGPL-3.0-only
"""One look of the server at the schedules. Every schedule is handled in its own transaction.

``settle``          a request that was asked: start it once the person approved it, close it when nobody answered in
                    time, or note the refusal. Starting is ``request_runs.start``, which checks the approval itself.
``fire_time``       a time has come: ask once for the latest one; earlier ones are only counted.
``fire_document``   the document has a newer version: ask for that version. It replaces a request that still waits for
                    an answer about an older one.

Nothing here approves. The schedule's row is locked while it fires and its next time is written in the same transaction
as the request, so a crash loses nothing and two servers ask once.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError
from pados.logging_config import get_logger
from pados.loop import scope_authority
from pados.operability.context import error_code_of
from pados.project_knowledge.errors import KnowledgeError
from pados.schedules import store
from pados.schedules.rules import due_now
from pados.work_kinds import inputs, registry
from pados.work_kinds.contract import FieldKind, Runs
from pados.work_kinds.inputs import InputRefused
from pados.work_management import request_runs
from pados.work_management.common import ARCHIVED_PROJECT, require_live_project, rows
from pados.work_management.http import model_ready
from pados.work_management.request_routes import input_binder

_LOG = get_logger("pados.schedules")
SessionFactory = Callable[[Any], AbstractContextManager[Session]]
LOOK_MAX = 100
_WAITS = {"PROJECT_HAS_ACTIVE_RUN", "PROJECT_IS_ARCHIVED"}  # one run at a time, and none while the project is archived
_CLOSED = (ProductControlError, InputRefused, KnowledgeError, ValueError, PermissionError)

_DUE = f"""
    SELECT s.id::text AS id, s.project_id::text AS project_id, s.work_kind, s.next_run_at
    FROM work_schedules s JOIN projects p ON p.id = s.project_id
    WHERE s.status = 'ACTIVE' AND s.trigger_kind = 'TIME' AND s.next_run_at <= :now AND p.status <> '{ARCHIVED_PROJECT}'
    ORDER BY s.next_run_at, s.id LIMIT {LOOK_MAX}"""
_WATCHED = f"""
    SELECT s.id::text AS id, s.project_id::text AS project_id, s.work_kind, s.document_id::text AS document_id,
           s.document_seen, s.ends_on
    FROM work_schedules s JOIN projects p ON p.id = s.project_id
    WHERE s.status = 'ACTIVE' AND s.trigger_kind = 'DOCUMENT' AND p.status <> '{ARCHIVED_PROJECT}'
    ORDER BY s.id LIMIT 1000"""
_ASKED = f"""
    SELECT r.id::text AS id FROM work_schedule_runs r WHERE r.state = 'ASKED' ORDER BY r.created_at, r.id LIMIT {LOOK_MAX * 10}"""
_LOCKED = """
    SELECT s.*, s.id::text AS id, s.project_id::text AS project_id FROM work_schedules s
    WHERE s.id = CAST(:id AS uuid) AND s.status = 'ACTIVE' FOR UPDATE SKIP LOCKED"""


class TryLater(RuntimeError):
    """Something PADOS needs is away for a moment; the schedule stays due."""


@dataclass(frozen=True)
class Ready:
    """What a request needs from elsewhere, read before the schedule is locked. ``away``: what is missing just now."""

    scope_version: int | None
    model: bool
    away: str | None


@dataclass(frozen=True)
class Firing:
    settings: Any
    sessions: SessionFactory
    knowledge: Any = None  # ``KnowledgeService`` or None

    # --- what waits for an answer -------------------------------------------------------------------------------------
    def asked(self) -> list[str]:
        with self.sessions(self.settings) as session:
            return [str(row["id"]) for row in rows(session, _ASKED, {})]

    def settle(self, run_id: str, now: datetime) -> str | None:
        """The state it has now, or None when it still waits or another server handles it."""
        with self.sessions(self.settings) as session:
            found = rows(session, """
                SELECT r.id::text AS id, r.request_id::text AS request_id, r.created_at, s.wait_hours,
                       s.project_id::text AS project_id
                FROM work_schedule_runs r JOIN work_schedules s ON s.id = r.schedule_id
                WHERE r.id = CAST(:id AS uuid) AND r.state = 'ASKED' FOR UPDATE OF r SKIP LOCKED""", {"id": run_id})
            if not found:
                return None
            state, code = self._answer(session, found[0], now)
            if state is not None:
                store.settle_run(session, run_id, state, now=now, code=code)
            return state

    def _answer(self, session: Session, run: Mapping[str, Any], now: datetime) -> tuple[str | None, str | None]:
        if run["request_id"] is None:
            return "FAILED", "WORK_REQUEST_NOT_FOUND"
        request = str(run["request_id"])
        state = str(request_runs.view(session, request)["state"])
        if state == "WAITING_APPROVAL":
            if now < run["created_at"] + timedelta(hours=int(run["wait_hours"])):
                return None, None
            closed = store.close_request(session, request, reason="nobody answered in time",
                                         key=f"schedule-expired:{run['id']}")
            return ("EXPIRED", None) if closed else (None, None)
        if state == "APPROVED":
            return self._start(session, str(run["project_id"]), request)
        return {"STARTED": ("STARTED", None), "REFUSED": ("REFUSED", None),
                "APPROVAL_EXPIRED": ("EXPIRED", None)}.get(state, ("FAILED", state))

    def _start(self, session: Session, project: str, request: str) -> tuple[str | None, str | None]:
        try:
            with session.begin_nested():
                require_live_project(session, project)
                request_runs.start(session, request, settings=self.settings)
        except _CLOSED as exc:
            code = error_code_of(exc)
            if code in _WAITS:  # it starts after that, while its approval lasts
                return None, None
            return "FAILED", code  # it stays approved: the recovery page offers to start it and shows this refusal
        return "STARTED", None

    # --- a time has come ----------------------------------------------------------------------------------------------
    def due(self, now: datetime) -> list[dict[str, Any]]:
        with self.sessions(self.settings) as session:
            return rows(session, _DUE, {"now": now})

    def fire_time(self, found: Mapping[str, Any], now: datetime) -> str | None:
        """The state of the new row in the history, or None when another server was first."""
        ready = self._ready(found)
        with self.sessions(self.settings) as session:
            locked = rows(session, _LOCKED, {"id": found["id"]})
            if not locked or locked[0]["next_run_at"] != found["next_run_at"]:
                return None
            row = locked[0]
            due = due_now(store.rule_of(row), row["next_run_at"], now)
            if due.late and row["late_policy"] == "SKIP":
                state = self._record(session, row, now, due_at=due.latest, state="MISSED", missed=due.missed + 1)
            elif self._waiting(session, row["id"]):
                state = self._record(session, row, now, due_at=due.latest, state="SKIPPED_WAITING", missed=due.missed)
            else:
                state = self._ask(session, row, ready, now, due_at=due.latest, missed=due.missed)
            self._go_on(session, row, asked=state == "ASKED", following=due.following)
            return state

    def _go_on(self, session: Session, row: Mapping[str, Any], *, asked: bool, following: datetime | None) -> None:
        """Count the request, and write the next time or the end."""
        count = int(row["asked"]) + asked
        session.execute(text("UPDATE work_schedules SET asked = :asked WHERE id = CAST(:id AS uuid)"),
                        {"id": row["id"], "asked": count})
        if row["max_requests"] is not None and count >= int(row["max_requests"]):
            store.set_status(session, str(row["id"]), "ENDED", "SCHEDULE_COUNT_REACHED")
        elif row["trigger_kind"] == "TIME" and following is None:
            store.set_status(session, str(row["id"]), "ENDED", "SCHEDULE_LAST_TIME_PASSED")
        else:
            store.advance(session, str(row["id"]), following)

    # --- the document has a new version -------------------------------------------------------------------------------
    def watched(self) -> list[dict[str, Any]]:
        if self.knowledge is None:
            return []
        with self.sessions(self.settings) as session:
            return rows(session, _WATCHED, {})

    def fire_document(self, found: Mapping[str, Any], now: datetime) -> str | None:
        if found["ends_on"] is not None and now.astimezone().date() > found["ends_on"]:
            self._stop(found, "ENDED", "SCHEDULE_LAST_TIME_PASSED")
            return None
        try:
            document = self.knowledge.document(found["project_id"], found["document_id"])
        except KnowledgeError as exc:
            if exc.code != "KNOWLEDGE_NOT_FOUND":
                raise
            self._stop(found, "PAUSED", "SCHEDULE_DOCUMENT_GONE")
            return None
        newest = document["latest_version"]
        latest = int(newest["ordinal"]) if newest else 0
        if latest <= int(found["document_seen"]):
            return None
        ready = self._ready(found)
        with self.sessions(self.settings) as session:
            locked = rows(session, _LOCKED, {"id": found["id"]})
            if not locked or int(locked[0]["document_seen"]) >= latest:
                return None
            row = locked[0]
            waiting = self._waiting(session, row["id"])
            if waiting and not self._replace(session, waiting, now):
                return None  # the person answers it at this moment; look again
            session.execute(text("UPDATE work_schedules SET document_seen = :seen WHERE id = CAST(:id AS uuid)"),
                            {"id": row["id"], "seen": latest})
            state = self._ask(session, row, ready, now, due_at=now, version=latest,
                              missed=latest - int(row["document_seen"]) - 1)
            self._go_on(session, row, asked=state == "ASKED", following=None)
            return state

    def _stop(self, found: Mapping[str, Any], status: str, code: str) -> None:
        with self.sessions(self.settings) as session:
            if rows(session, _LOCKED, {"id": found["id"]}):
                store.set_status(session, str(found["id"]), status, code)

    def _replace(self, session: Session, waiting: Mapping[str, Any], now: datetime) -> bool:
        view = request_runs.view(session, str(waiting["request_id"]))
        if view["state"] != "WAITING_APPROVAL":
            return False  # answered: ``settle`` handles it first
        if not store.close_request(session, view["id"], reason="a newer version of the document was imported",
                                   key=f"schedule-replaced:{waiting['id']}"):
            return False
        store.settle_run(session, str(waiting["id"]), "REPLACED", now=now)
        return True

    # --- asking -------------------------------------------------------------------------------------------------------
    def _ready(self, found: Mapping[str, Any]) -> Ready:
        kind = registry.work_kind(str(found["work_kind"]))
        version = scope_authority.read_current_scope_version(self.settings, str(found["project_id"]))
        local = kind is not None and kind.runs is Runs.LOCAL_MODEL
        model = local and model_ready(self.settings, str(found["project_id"]))
        away = "TASK_ENVELOPE_SCOPE_VERSION_UNAVAILABLE" if version is None else (
            "LOCAL_MODEL_NOT_READY" if local and not model else None)
        return Ready(version, model, away)

    @staticmethod
    def _waiting(session: Session, schedule_id: str) -> dict[str, Any] | None:
        found = rows(session, "SELECT id::text AS id, request_id::text AS request_id FROM work_schedule_runs "
                              "WHERE schedule_id = CAST(:id AS uuid) AND state = 'ASKED'", {"id": schedule_id})
        return found[0] if found else None

    def _ask(self, session: Session, row: Mapping[str, Any], ready: Ready, now: datetime, *,
             due_at: datetime, missed: int, version: int | None = None) -> str:
        if ready.away:
            raise TryLater(ready.away)  # nothing of this look is kept: the time or the version is asked for later
        request_id, code = None, None
        moment = f"v{version}" if version is not None else due_at.isoformat()
        try:
            with session.begin_nested():
                made = request_runs.ask(session, str(row["project_id"]), request_runs.WorkAsk(
                    title=str(row["title"]), text=str(row["body"]), work_kind=str(row["work_kind"]),
                    inputs=_choice(row, version), idempotency_key=f"schedule:{row['id']}:{moment}"),
                    scope_version=ready.scope_version, model_ready=ready.model, bind=self._binder(row, version),
                    settings=self.settings,
                    note=f"Asked by a schedule ({row['title']}). It starts by itself once you approve it.")
                request_id = str(made["id"])
        except _CLOSED as exc:
            if isinstance(exc, KnowledgeError) and exc.code == "KNOWLEDGE_UNAVAILABLE":
                raise TryLater(exc.code) from exc
            code = error_code_of(exc)
        return self._record(session, row, now, due_at=due_at, state="ASKED" if request_id else "FAILED", missed=missed,
                            version=version, request_id=request_id, code=code)

    def _binder(self, row: Mapping[str, Any], version: int | None) -> Any:
        bind = input_binder(str(row["project_id"]), self.sessions, self.settings, self.knowledge)
        if bind is None:
            return None
        frozen = _documents(row["work_inputs"], None if version is None else str(row["document_id"]))

        def _bind(kind: Any, raw: Mapping[str, Any]) -> dict[str, Any]:
            values = bind(kind, raw)
            if not frozen.items() <= _documents(values, None).items():
                raise InputRefused("WORK_DOCUMENT_CHANGED")
            return values

        return _bind

    @staticmethod
    def _record(session: Session, row: Mapping[str, Any], now: datetime, *, due_at: datetime, state: str, missed: int,
                version: int | None = None, request_id: str | None = None, code: str | None = None) -> str:
        session.execute(text("""
            INSERT INTO work_schedule_runs(schedule_id, due_at, document_version, state, code, missed, request_id,
              created_at, settled_at)
            VALUES (CAST(:schedule AS uuid), :due_at, :version, :state, :code, :missed, CAST(:request AS uuid), :now,
              CASE WHEN :state = 'ASKED' THEN NULL ELSE CAST(:now AS timestamptz) END)"""),
            {"schedule": str(row["id"]), "due_at": due_at, "version": version, "state": state, "code": code,
             "missed": missed, "request": request_id, "now": now})
        return state


def _choice(row: Mapping[str, Any], version: int | None) -> dict[str, Any]:
    """The frozen request as a person would enter it, with the new version of the watched document."""
    kind = registry.work_kind(str(row["work_kind"]))
    if kind is None:
        return dict(row["work_inputs"])
    raw = inputs.raw_values(kind, row["work_inputs"])
    if version is None:
        return raw
    documents = {field.name for field in kind.inputs if field.kind is FieldKind.DOCUMENTS}
    return {name: [{**item, "version": version} if item["document_id"] == str(row["document_id"]) else item
                   for item in value] if name in documents else value for name, value in raw.items()}


def _documents(values: Mapping[str, Any], leave_out: str | None) -> dict[tuple[str, int], tuple[str, str]]:
    """What fixes each chosen document: the digests of its file and of the text that was read."""
    return {(item["document_id"], int(item["version"])): (item["sha256"], item["text_sha256"])
            for value in values.values() if isinstance(value, list) for item in value
            if isinstance(item, dict) and "text_sha256" in item and item["document_id"] != leave_out}


def look(firing: Firing, now: Callable[[], datetime], *, documents: bool, stopping: Callable[[], bool],
         rest: Callable[[str], bool]) -> list[tuple[str, str]]:
    """One look at everything. Answers what could not be done now, as (id, code); ``rest`` skips what failed just now."""
    trouble: list[tuple[str, str]] = []

    def each(found: list[Any], key: Callable[[Any], str], act: Callable[[Any], object]) -> None:
        for item in found:
            if stopping() or rest(key(item)):
                continue
            try:
                act(item)
            except Exception as exc:  # noqa: BLE001 - one schedule in trouble must not keep the others waiting
                code = "DATABASE_UNAVAILABLE" if isinstance(exc, SQLAlchemyError) else (
                    str(exc) if isinstance(exc, TryLater) else error_code_of(exc))
                _LOG.warning("schedules.try_later", error_code=code, error_type=type(exc).__name__)
                trouble.append((key(item), code))

    each(firing.asked(), str, lambda run: firing.settle(run, now()))
    each(firing.due(now()), lambda row: str(row["id"]), lambda row: firing.fire_time(row, now()))
    if documents:
        each(firing.watched(), lambda row: str(row["id"]), lambda row: firing.fire_document(row, now()))
    return trouble
