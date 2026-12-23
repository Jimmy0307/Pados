# SPDX-License-Identifier: AGPL-3.0-only
"""Routes of the schedules, behind the same ``control_auth`` as every control route.

Session scope: a paired browser may set up, pause, resume and delete. That gives it no more than it has, because it may
already ask for the same work; each time still needs its own approval.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy.orm import Session

from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.service import KnowledgeService
from pados.schedules import store
from pados.work_kinds.registry import SUMMARY
from pados.work_management.common import WorkRefused
from pados.work_management.http import model_ready, run
from pados.work_management.request_routes import input_binder

SessionFactory = Callable[[Any], AbstractContextManager[Session]]
InSession = Callable[[Callable[[Session], dict[str, Any]]], object]
PROJECT_SCHEDULES = "/control/projects/{project_id}/schedules"
SCHEDULE = "/control/schedules/{schedule_id}"


def _lookup(knowledge: KnowledgeService | None, project_id: str) -> store.DocumentLookup | None:
    if knowledge is None:
        return None

    def _find(document_id: str) -> dict[str, Any]:
        try:
            found = knowledge.document(project_id, document_id)
        except KnowledgeError as exc:
            if exc.code == "KNOWLEDGE_NOT_FOUND":
                raise WorkRefused("WORK_DOCUMENT_NOT_FOUND", 422) from None
            raise
        if found["latest_version"] is None:
            raise WorkRefused("WORK_DOCUMENT_NOT_FOUND", 422)
        return found

    return _find


def _in_session(settings: Any, session_scope: SessionFactory) -> InSession:
    def _on(act: Callable[[Session], dict[str, Any]]) -> object:
        def _act() -> dict[str, Any]:
            with session_scope(settings) as session:
                return act(session)

        return run(_act)

    return _on


def register_schedule_routes(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory,
                             knowledge: KnowledgeService | None) -> None:
    ControlAuth = Annotated[None, control_auth]

    on = _in_session(settings, session_scope)

    def runner() -> dict[str, Any]:
        found = getattr(app.state, "pados_schedules", None)
        return {"state": "NOT_STARTED", "error": None} if found is None else dict(found.view())

    @app.get("/control/schedules")
    def schedule_list(_: ControlAuth) -> object:
        """Over all projects, for the monitor and today."""
        return on(lambda session: {"schedules": store.list_schedules(session, None), "runner": runner()})

    @app.get(PROJECT_SCHEDULES)
    def project_schedule_list(project_id: UUID, _: ControlAuth) -> object:
        return on(lambda session: {"schedules": store.list_schedules(session, str(project_id)), "runner": runner()})

    @app.post(PROJECT_SCHEDULES)
    def schedule_create(project_id: UUID, payload: store.ScheduleCreate, _: ControlAuth) -> object:
        project = str(project_id)

        def _create() -> dict[str, Any]:
            ready = payload.work_kind == SUMMARY and model_ready(settings, project)
            with session_scope(settings) as session:
                return {"schedule": store.create(session, project, payload, now=store.utc_now(), model_ready=ready,
                                                 bind=input_binder(project, session_scope, settings, knowledge),
                                                 lookup=_lookup(knowledge, project))}

        return run(_create)

    @app.get(SCHEDULE)
    def schedule_view(schedule_id: UUID, _: ControlAuth) -> object:
        return on(lambda session: {"schedule": store.view(session, str(schedule_id))})

    _register_changes(app, on, control_auth, knowledge)


def _register_changes(app: FastAPI, on: InSession, control_auth: Any, knowledge: KnowledgeService | None) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(SCHEDULE + "/pause")
    def schedule_pause(schedule_id: UUID, payload: store.ScheduleRevision, _: ControlAuth) -> object:
        return on(lambda session: {"schedule": store.pause(session, str(schedule_id), payload.expected_revision)})

    @app.post(SCHEDULE + "/resume")
    def schedule_resume(schedule_id: UUID, payload: store.ScheduleRevision, _: ControlAuth) -> object:
        def _resume(session: Session) -> dict[str, Any]:
            project = str(store.view(session, str(schedule_id), most=1)["project_id"])
            return {"schedule": store.resume(session, str(schedule_id), payload.expected_revision, now=store.utc_now(),
                                             lookup=_lookup(knowledge, project))}

        return on(_resume)

    @app.post(SCHEDULE + "/delete")
    def schedule_delete(schedule_id: UUID, payload: store.ScheduleRevision, _: ControlAuth) -> object:
        return on(lambda session: store.delete(session, str(schedule_id), payload.expected_revision,
                                               now=store.utc_now()))
