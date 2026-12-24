# SPDX-License-Identifier: AGPL-3.0-only
"""Routes of the research campaigns, behind the same ``control_auth`` as every control route.

Session scope: they create a draft goal with a task, edit that task and ask for work, all of which a paired browser may
do already. Confirming the question stays on the goal route and approving a step on the approval route.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy.orm import Session

from pados.loop import scope_authority
from pados.project_knowledge.service import KnowledgeService
from pados.research_campaigns import service
from pados.work_management.http import model_ready, run
from pados.work_management.request_routes import input_binder

SessionFactory = Callable[[Any], AbstractContextManager[Session]]
CAMPAIGNS = "/control/projects/{project_id}/research"
CAMPAIGN = CAMPAIGNS + "/{goal_id}"


def register_research_routes(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory,
                             knowledge: KnowledgeService | None) -> None:
    ControlAuth = Annotated[None, control_auth]

    def changed(project: str, change: Callable[[Session], str]) -> object:
        """Make the change and answer with the campaign as it stands."""
        def _act() -> dict[str, Any]:
            ready = model_ready(settings, project)
            with session_scope(settings) as session:
                goal = change(session)
                return {"campaign": service.view(session, project, goal, model_ready=ready)}

        return run(_act)

    def binder(project: str) -> Any:
        return input_binder(project, session_scope, settings, knowledge)

    @app.get(CAMPAIGNS)
    def research_list(project_id: UUID, _: ControlAuth) -> object:
        def _list() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"campaigns": service.list_campaigns(session, str(project_id))}

        return run(_list)

    @app.get(CAMPAIGN)
    def research_view(project_id: UUID, goal_id: UUID, _: ControlAuth) -> object:
        return changed(str(project_id), lambda _session: str(goal_id))

    @app.post(CAMPAIGNS)
    def research_create(project_id: UUID, payload: service.CampaignCreate, _: ControlAuth) -> object:
        project = str(project_id)
        return changed(project, lambda session: service.create(session, project, payload, binder(project)))

    @app.post(CAMPAIGN + "/edit")
    def research_edit(project_id: UUID, goal_id: UUID, payload: service.CampaignEdit, _: ControlAuth) -> object:
        project = str(project_id)
        return changed(project, lambda session: service.edit(session, project, str(goal_id), payload, binder(project)))

    @app.post(CAMPAIGN + "/steps")
    def research_step(project_id: UUID, goal_id: UUID, payload: service.StepAsk, _: ControlAuth) -> object:
        def _ask() -> dict[str, Any]:
            project = str(project_id)
            ready = model_ready(settings, project)
            version = scope_authority.read_current_scope_version(settings, project)  # another database
            with session_scope(settings) as session:
                return {"run": service.ask_step(session, project, str(goal_id), payload, scope_version=version,
                                                model_ready=ready, bind=binder(project), settings=settings)}

        return run(_ask)
