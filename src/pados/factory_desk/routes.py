# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes of the factory pages, behind the single ``control_auth`` of ``pados.api.app``.

Session scope (``pados.identity.scopes``): a paired browser may write plan drafts, start a run that a person approved at
a terminal, stop it and discard it. There is no route that approves a plan, answers a Decision Request or makes a pull
request, and none is to be added: those need a typed confirmation at a terminal.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, Query
from sqlalchemy.orm import Session

from pados.factory_desk.actions import RunDesk
from pados.factory_desk.background import supervise
from pados.factory_desk.plans import DraftAsk, DraftEdit, DraftRevision, PlanDesk
from pados.factory_desk.run_detail import run_diff
from pados.factory_desk.supervisor import FactorySupervisor, spawn
from pados.work_management import factory_view
from pados.work_management.http import run

RUNS = "/control/factory-runs"
RUN = RUNS + "/{run_id}"
DRAFTS = "/control/factory-drafts"
DRAFT = DRAFTS + "/{draft_id}"


def register_factory_routes(app: FastAPI, settings: Any, *, control_auth: Any,
                            session_scope: Callable[[Any], AbstractContextManager[Session]]) -> None:
    supervisor = FactorySupervisor(factory_view.factory_root, enabled=bool(getattr(settings, "step_driver_enabled", False)),
                                   start_process=lambda directory: spawn(directory, settings))
    supervise(app, supervisor)
    app.state.pados_factory_supervisor = supervisor
    _register_runs(app, RunDesk(factory_view.factory_root, supervisor, lambda: session_scope(settings), settings), control_auth)
    _register_drafts(app, PlanDesk(settings, session_scope, factory_view.factory_root), control_auth)


def _register_runs(app: FastAPI, desk: RunDesk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get(RUNS)
    def factory_runs(_: ControlAuth) -> object:
        return run(lambda: factory_view.list_factory_runs(factory_view.factory_root()))

    @app.get(RUN)
    def factory_run(run_id: str, _: ControlAuth) -> object:
        return run(lambda: desk.page(run_id))

    @app.get(RUN + "/diff")
    def factory_run_diff(run_id: str, _: ControlAuth, decision_id: Annotated[str | None, Query(max_length=64)] = None) -> object:
        return run(lambda: {"diff": run_diff(factory_view.factory_root(), run_id, decision_id)})

    @app.post(RUN + "/start")
    def factory_run_start(run_id: str, _: ControlAuth) -> object:
        return run(lambda: desk.start(run_id))

    @app.post(RUN + "/stop")
    def factory_run_stop(run_id: str, _: ControlAuth) -> object:
        return run(lambda: desk.stop(run_id))

    @app.post(RUN + "/discard")
    def factory_run_discard(run_id: str, _: ControlAuth) -> object:
        return run(lambda: desk.discard(run_id))


def _register_drafts(app: FastAPI, desk: PlanDesk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get(DRAFTS)
    def factory_drafts(_: ControlAuth) -> object:
        return run(desk.drafts)

    @app.get(DRAFT)
    def factory_draft(draft_id: str, _: ControlAuth) -> object:
        return run(lambda: desk.one(draft_id))

    @app.post("/control/projects/{project_id}/factory-drafts")
    def factory_draft_write(project_id: UUID, payload: DraftAsk, _: ControlAuth) -> object:
        return run(lambda: desk.write(str(project_id), payload))

    @app.post(DRAFT + "/edit")
    def factory_draft_edit(draft_id: str, payload: DraftEdit, _: ControlAuth) -> object:
        return run(lambda: desk.change(draft_id, payload))

    @app.post(DRAFT + "/submit")
    def factory_draft_submit(draft_id: str, payload: DraftRevision, _: ControlAuth) -> object:
        """Asks a person at a terminal; it approves nothing."""
        return run(lambda: desk.submit(draft_id, payload.revision))

    @app.post(DRAFT + "/delete")
    def factory_draft_delete(draft_id: str, payload: DraftRevision, _: ControlAuth) -> object:
        return run(lambda: desk.delete(draft_id, payload.revision))
