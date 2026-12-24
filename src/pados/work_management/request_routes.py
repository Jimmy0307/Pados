# SPDX-License-Identifier: AGPL-3.0-only
"""Routes for the kinds of work, one work request from ask to run, and the files a job made.

Same single ``control_auth`` as every control route. Session scope: a paired browser may ask, ask again and start (the
same authority as the request, approval and loop routes it already has) and read. Approving stays on the approval route.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.config import artifact_root
from pados.enterprise.classification import DataClassification, parse_classification
from pados.file_response import file_response
from pados.loop import scope_authority
from pados.project_knowledge.service import KnowledgeService
from pados.work_kinds import registry
from pados.work_kinds.contract import FieldKind, WorkKind
from pados.work_kinds.language_servers import AllowedServer, language_servers
from pados.work_kinds.pictures import ProjectPictures
from pados.work_kinds.project_checks import CheckError, ProjectCheck, ProjectCheckStore, registered_checks
from pados.work_management import outputs, request_runs, run_close, run_memories
from pados.work_management.common import WorkRefused
from pados.work_management.http import models_ready, run
from pados.work_management.tasks import InputBinder

SessionFactory = Callable[[Any], AbstractContextManager[Session]]
REQUEST = "/control/work-requests/{request_id}"


def input_binder(project_id: str, session_scope: SessionFactory, settings: Any,
                 knowledge: KnowledgeService | None) -> InputBinder | None:
    """None without project knowledge: then every input except documents works (``tasks.bind_plain``)."""
    if knowledge is None:
        return None

    def level() -> DataClassification:
        with session_scope(settings) as session:
            found = session.execute(text("SELECT classification FROM projects WHERE id = CAST(:id AS uuid)"),
                                    {"id": project_id}).scalar_one_or_none()
        if found is None:
            raise WorkRefused("PROJECT_NOT_FOUND", 404)
        return parse_classification(found)

    def pictures() -> ProjectPictures:
        with session_scope(settings) as session:
            root = session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:id AS uuid)"),
                                   {"id": project_id}).scalar_one()
        return ProjectPictures(settings, project_id, Path(str(root)), knowledge)

    return request_runs.binder(project_id, level=level, reader=knowledge, checks=registered_checks(settings),
                               pictures=pictures)


def _kinds(settings: Any, project_id: str | None) -> dict[str, Any]:
    """Every kind with the form it needs. ``refusal`` says why one can not run for this project now."""
    ready = (models_ready(settings, project_id, registry.model_kinds()) if project_id else None) or False
    found = registry.discover()
    problems = list(found.problems)
    try:
        checks = ProjectCheckStore(settings.project_checks_path).of_project(project_id) if project_id else ()
    except CheckError as exc:
        checks, problems = (), [*problems, exc.code]
    try:
        servers = language_servers(settings).allowed()
    except CheckError as exc:
        servers, problems = (), [*problems, exc.code]
    return {"kinds": [{**registry.kind_view(kind, checks, servers), "refusal": _refusal(kind, ready, checks, servers)}
                      for kind in found.kinds.values()], "problems": problems}


def _refusal(kind: WorkKind, ready: bool | frozenset[str], checks: tuple[ProjectCheck, ...],
             servers: tuple[AllowedServer, ...]) -> str | None:
    if (refusal := registry.model_refusal(kind, ready)) is not None:
        return refusal
    needs = {field.kind for field in kind.inputs}
    if FieldKind.LANGUAGE_SERVER in needs and not servers:
        return "LANGUAGE_SERVERS_NONE"
    return "PROJECT_CHECKS_NONE" if FieldKind.PROJECT_CHECK in needs and not checks else None


def register_request_routes(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory,
                            knowledge: KnowledgeService | None) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get("/control/work-kinds")
    def work_kinds(_: ControlAuth, project_id: UUID | None = None) -> object:
        return run(lambda: _kinds(settings, str(project_id) if project_id else None))

    @app.post("/control/projects/{project_id}/work-requests")
    def work_request_ask(project_id: UUID, payload: request_runs.WorkAsk, _: ControlAuth) -> object:
        def _ask() -> dict[str, Any]:
            project = str(project_id)
            ready = models_ready(settings, project, [payload.work_kind]) or False
            # Read before the transaction, as for a goal plan: it is another database.
            version = scope_authority.read_current_scope_version(settings, project)
            with session_scope(settings) as session:
                return {"run": request_runs.ask(session, project, payload, scope_version=version, model_ready=ready,
                                                bind=input_binder(project, session_scope, settings, knowledge),
                                                settings=settings)}

        return run(_ask)

    def _on(request_id: UUID, act: Callable[[Session, str], dict[str, Any]]) -> object:
        def _act() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"run": act(session, str(request_id))}

        return run(_act)

    @app.get(REQUEST + "/run")
    def work_request_view(request_id: UUID, _: ControlAuth) -> object:
        return _on(request_id, request_runs.view)

    @app.post(REQUEST + "/plan")
    def work_request_plan(request_id: UUID, _: ControlAuth) -> object:
        """Asks for a new approval when the last one is no longer in force. It approves nothing."""
        return _on(request_id, lambda session, wanted: request_runs.propose(session, wanted, settings=settings))

    @app.post(REQUEST + "/start")
    def work_request_start(request_id: UUID, _: ControlAuth) -> object:
        return _on(request_id, lambda session, wanted: request_runs.start(session, wanted, settings=settings))

    @app.post(REQUEST + "/dismiss")
    def work_request_dismiss(request_id: UUID, _: ControlAuth) -> object:
        """Puts a task from the phone aside. Refused for every request that has an approval."""
        return _on(request_id, request_runs.dismiss)

    @app.post("/control/loops/{loop_id}/close")
    def work_run_close(loop_id: UUID, _: ControlAuth) -> object:
        """Ends a waiting run that made files. The person has seen what is missing; it is not a success."""
        def _close() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"loop": run_close.close_seen(session, str(loop_id))}

        return run(_close)

    @app.get("/control/loops/{loop_id}/memories")
    def work_run_memories(loop_id: UUID, _: ControlAuth) -> object:
        def _read() -> dict[str, Any]:
            with session_scope(settings) as session:
                return run_memories.of_run(session, str(loop_id))

        return run(_read)

    @app.get("/control/jobs/{job_id}/outputs")
    def work_job_outputs(job_id: UUID, _: ControlAuth) -> object:
        def _list() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"outputs": outputs.list_outputs(session, str(job_id))}

        return run(_list)

    @app.get("/control/jobs/{job_id}/outputs/{name}", response_class=Response)
    def work_job_output(job_id: UUID, name: str, _: ControlAuth) -> Response:
        def _read() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"file": outputs.read_output(session, artifact_root(settings), str(job_id), name)}

        found: outputs.OutputContent = run(_read)["file"]
        return file_response(found.name, found.media_type, found.sha256, found.data)
