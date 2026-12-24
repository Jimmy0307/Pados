# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes of the planning pages: today, board and timeline, links, milestones, search, project changes, files.

Session scope (``pados.identity.scopes``): a paired browser may use all of them. They hold a person's own text and
dates, authorize nothing and start nothing; archiving can be undone and nothing here deletes a goal, task or project.
Each route that names a project answers for that project only.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Protocol
from uuid import UUID

from fastapi import FastAPI, Query
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.work_kinds.registry import SUMMARY
from pados.work_management import board, factory_view, links, planning, portfolio, project_admin, search, text_search, today, transfer
from pados.work_management.common import load_goal
from pados.work_management.http import model_ready, run
from pados.work_management.routes import GOAL, goal_page
from pados.work_management.task_records import load_tasks

PROJECT = "/control/projects/{project_id}"
MILESTONE = PROJECT + "/milestones/{milestone_id}"


class Knowledge(search.DocumentTitles, text_search.PassageSearch, Protocol):
    """What the two searches need of project knowledge."""


@dataclass(frozen=True)
class _Desk:
    settings: Any
    session_scope: Callable[[Any], AbstractContextManager[Session]]

    def ask(self, work: Callable[[Session], dict[str, Any]]) -> dict[str, Any]:
        """One transaction; its answer, or the refusal as an HTTP error."""
        def _ask() -> dict[str, Any]:
            with self.session_scope(self.settings) as session:
                return work(session)

        return run(_ask)

    def goal_after(self, project_id: str, goal_id: str, change: Callable[[Session], None]) -> dict[str, Any]:
        """Make one change of a goal, then answer with its page like the other goal routes."""
        def _change() -> dict[str, Any]:
            with self.session_scope(self.settings) as session:
                change(session)
            with self.session_scope(self.settings) as session:
                wanted = any(row["work_kind"] == SUMMARY
                             for row in load_tasks(session, load_goal(session, project_id, goal_id)))
            ready = model_ready(self.settings, project_id) if wanted else None
            with self.session_scope(self.settings) as session:
                return goal_page(session, project_id, goal_id, ready)

        return run(_change)


def register_planning_routes(app: FastAPI, settings: Any, *, control_auth: Any,
                             session_scope: Callable[[Any], AbstractContextManager[Session]],
                             knowledge: Knowledge | None = None) -> None:
    desk = _Desk(settings, session_scope)
    _register_overview(app, desk, control_auth, knowledge)
    _register_dates(app, desk, control_auth)
    _register_links(app, desk, control_auth)
    _register_project(app, desk, control_auth)
    _register_files(app, desk, control_auth)


def _register_overview(app: FastAPI, desk: _Desk, control_auth: Any, knowledge: Knowledge | None) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get("/control/today")
    def work_today(_: ControlAuth, day: date | None = None) -> object:
        return desk.ask(lambda session: today.today_view(session, factory_view.factory_root(), today.day_of_person(day)))

    @app.get(PROJECT + "/progress")
    def work_project_progress(project_id: UUID, _: ControlAuth, day: date | None = None) -> object:
        return desk.ask(lambda session: portfolio.project_progress(session, str(project_id), today.day_of_person(day)))

    @app.post("/control/project-order")
    def work_project_order(payload: portfolio.ProjectOrder, _: ControlAuth, day: date | None = None) -> object:
        """Where each project stands on Today. It changes no date, no priority and starts nothing."""
        def _order(session: Session) -> dict[str, Any]:
            portfolio.set_order(session, payload)
            return today.today_view(session, factory_view.factory_root(), today.day_of_person(day))

        return desk.ask(_order)

    @app.get("/control/search")
    def work_search(_: ControlAuth, q: Annotated[str, Query(max_length=400)], project_id: UUID | None = None) -> object:
        def _search() -> dict[str, Any]:
            workspace = str(getattr(desk.settings, "product_workspace_root", "") or "")
            with desk.session_scope(desk.settings) as session:
                found = search.search_work(session, q, str(project_id) if project_id else None, workspace=workspace)
            return search.answer(found, knowledge)

        return run(_search)

    @app.get("/control/search/text")
    def work_search_text(_: ControlAuth, q: Annotated[str, Query(max_length=400)], project_id: UUID | None = None,
                         ceiling: DataClassification = DataClassification.RESTRICTED) -> object:
        """Inside documents and memories; ``ceiling`` is the highest level the person wants to see on this screen."""
        return run(lambda: text_search.search_text(
            lambda: desk.session_scope(desk.settings), knowledge, q, str(project_id) if project_id else None, ceiling))

    @app.get(PROJECT + "/planning")
    def work_planning(project_id: UUID, _: ControlAuth) -> object:
        return desk.ask(lambda session: board.planning_page(session, str(project_id)))


def _register_dates(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    def milestones(project_id: UUID, change: Callable[[Session], object]) -> dict[str, Any]:
        def _change(session: Session) -> dict[str, Any]:
            change(session)
            return {"milestones": planning.list_milestones(session, str(project_id))}

        return desk.ask(_change)

    @app.post(GOAL + "/schedule")
    def work_goal_schedule(project_id: UUID, goal_id: UUID, payload: planning.GoalSchedule, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.goal_after(*ids, lambda session: planning.schedule_goal(session, *ids, payload))

    @app.post(PROJECT + "/milestones")
    def work_milestone_create(project_id: UUID, payload: planning.MilestoneCreate, _: ControlAuth) -> object:
        return milestones(project_id, lambda session: planning.create_milestone(session, str(project_id), payload))

    @app.post(MILESTONE + "/edit")
    def work_milestone_edit(project_id: UUID, milestone_id: UUID, payload: planning.MilestoneEdit,
                            _: ControlAuth) -> object:
        return milestones(project_id, lambda session: planning.edit_milestone(session, str(project_id),
                                                                              str(milestone_id), payload))

    @app.post(MILESTONE + "/archive")
    def work_milestone_archive(project_id: UUID, milestone_id: UUID, payload: planning.MilestoneArchive,
                               _: ControlAuth) -> object:
        return milestones(project_id, lambda session: planning.archive_milestone(session, str(project_id),
                                                                                 str(milestone_id), payload))


def _register_links(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(GOAL + "/links")
    def work_link_add(project_id: UUID, goal_id: UUID, payload: links.LinkAdd, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.goal_after(*ids, lambda session: links.add_link(session, *ids, payload))

    @app.post(GOAL + "/links/remove")
    def work_link_remove(project_id: UUID, goal_id: UUID, payload: links.LinkRemove, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.goal_after(*ids, lambda session: links.remove_link(session, *ids, payload.link_id))


def _register_project(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(PROJECT + "/rename")
    def work_project_rename(project_id: UUID, payload: project_admin.ProjectRename, _: ControlAuth) -> object:
        return desk.ask(lambda session: {"project": project_admin.rename_project(session, str(project_id), payload)})

    @app.post(PROJECT + "/archive")
    def work_project_archive(project_id: UUID, payload: project_admin.ProjectArchive, _: ControlAuth) -> object:
        return desk.ask(lambda session: {"project": project_admin.archive_project(session, str(project_id), payload)})

    @app.post(PROJECT + "/restore")
    def work_project_restore(project_id: UUID, payload: project_admin.ProjectArchive, _: ControlAuth) -> object:
        return desk.ask(lambda session: {"project": project_admin.restore_project(session, str(project_id), payload)})


def _register_files(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get(PROJECT + "/export")
    def work_export(project_id: UUID, _: ControlAuth) -> object:
        return desk.ask(lambda session: transfer.export_project(session, str(project_id)))

    @app.get(PROJECT + "/export/tasks-csv")
    def work_export_csv(project_id: UUID, _: ControlAuth) -> object:
        """The text of the file inside the answer, so that the page can read refusals the same way everywhere."""
        return desk.ask(lambda session: transfer.export_csv(session, str(project_id)))

    @app.post(PROJECT + "/import/preview")
    def work_import_preview(project_id: UUID, payload: transfer.ImportPreview, _: ControlAuth) -> object:
        """Writes nothing: the import is made and taken back in one transaction."""
        return desk.ask(lambda session: transfer.preview_import(session, str(project_id), payload))

    @app.post(PROJECT + "/import")
    def work_import(project_id: UUID, payload: transfer.ImportApply, _: ControlAuth) -> object:
        return desk.ask(lambda session: transfer.apply_import(session, str(project_id), payload))
