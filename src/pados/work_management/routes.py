# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes of the web work loop, all behind the single ``control_auth`` of ``pados.api.app``.

Session scope (``pados.identity.scopes``): a paired browser may write goals and tasks, submit, start or withdraw a
plan (the same authority as the request, approval and loop routes it already has) and read the monitor, decisions,
recovery and settings pages. Changing a setting is control-token only: it can lengthen how long an approval or a
session is valid.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy.orm import Session

from pados.loop import scope_authority
from pados.project_knowledge.service import KnowledgeService
from pados.work_management import (
    achievement,
    decisions,
    factory_view,
    goals,
    plans,
    recovery,
    runs,
    settings_page,
    tasks,
)
from pados.work_management.common import GoalLineage, load_goal
from pados.work_management.http import model_ready, run
from pados.work_management.plan_records import goal_plans
from pados.work_management.request_routes import input_binder, register_request_routes
from pados.work_management.states import run_marks, task_states
from pados.work_kinds.registry import SUMMARY, labelled

SessionFactory = Callable[[Any], AbstractContextManager[Session]]
GOALS = "/control/projects/{project_id}/goals"
GOAL = GOALS + "/{goal_id}"
TASK = GOAL + "/tasks/{task_id}"
MAP_GOALS_MAX = 50
_MAP_TASK = ("id", "parent_id", "title", "state", "source", "waiting_for", "depends_on", "work_kind", "revision", "run")


def _task_rows(session: Session, goal: GoalLineage, active: list[dict[str, Any]],
               made: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tasks in tree order with the state the server computes and what each one waits for."""
    graph = tasks.build_graph(active, tasks.load_dependencies(session, goal))
    states = task_states(active, graph, run_marks(active, made))
    by_id = {row["id"]: row for row in active}
    return [{**by_id[item], **states[item], "depends_on": list(graph.depends_on.get(item, ()))}
            for item in graph.tree_order()]


def goal_map(session: Session, project_id: str) -> dict[str, Any]:
    """The open goals of a project with their tasks, for the map. Closed goals are only counted."""
    found = goals.list_goals(session, project_id)
    open_goals = [goal for goal in found if not goal.closed]
    entries = []
    for goal in open_goals[:MAP_GOALS_MAX]:
        active = tasks.load_tasks(session, goal)
        shown = _task_rows(session, goal, active, goal_plans(session, goal)) if active else []
        view = goals.goal_view(goal)
        entries.append({**{key: view[key] for key in ("id", "objective", "status", "version")},
                        "tasks": [{key: row[key] for key in _MAP_TASK} for row in shown]})
    return {"project_id": project_id, "goals": entries, "closed_goals": len(found) - len(open_goals),
            "truncated": len(open_goals) > MAP_GOALS_MAX}


def goal_page(session: Session, project_id: str, goal_id: str, ready: bool | None) -> dict[str, Any]:
    """Everything the goal page shows, read in one transaction so tasks, states and plan preview agree."""
    goal = load_goal(session, project_id, goal_id)
    everything = tasks.load_tasks(session, goal, archived=True)
    made = goal_plans(session, goal)
    shown = _task_rows(session, goal, [row for row in everything if row["archived_at"] is None], made)
    preview = plans.preview(session, project_id, goal_id, model_ready=bool(ready))
    views = [plans.plan_view(goal, row) for row in made]
    return {"goal": goals.goal_view(goal), "tasks": shown,
            "archived_tasks": [row for row in everything if row["archived_at"] is not None],
            "plans": [{**view, "steps": labelled(view["steps"])} for view in views], "model_ready": ready,
            "progress": achievement.progress(shown, made),
            "preview": {**preview, "steps": labelled(preview["steps"])},
            "history": goals.goal_history(session, goal)}


@dataclass(frozen=True)
class _Desk:
    """What the goal routes share: the settings, a transaction, and the page they all answer with."""

    settings: Any
    session_scope: SessionFactory
    knowledge: KnowledgeService | None

    def session(self) -> AbstractContextManager[Session]:
        return self.session_scope(self.settings)

    def ready_for(self, project_id: str, goal_id: str) -> bool | None:
        """Asked only when a task needs the model; ``None`` when nothing asked."""
        with self.session() as session:
            goal = load_goal(session, project_id, goal_id)
            wanted = any(row["work_kind"] == SUMMARY for row in tasks.load_tasks(session, goal))
        return model_ready(self.settings, project_id) if wanted else None

    def binder(self, project_id: str) -> tasks.InputBinder | None:
        return input_binder(project_id, self.session_scope, self.settings, self.knowledge)

    def page(self, project_id: str, goal_id: str) -> dict[str, Any]:
        ready = self.ready_for(project_id, goal_id)
        with self.session() as session:
            return goal_page(session, project_id, goal_id, ready)

    def changed(self, project_id: str, goal_id: str, act: Callable[[Session], Any]) -> dict[str, Any]:
        """Run one change in its own transaction, then answer with the page as it is now."""
        def _change() -> dict[str, Any]:
            with self.session() as session:
                act(session)
            return self.page(project_id, goal_id)

        return run(_change)


def register_work_routes(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory,
                         knowledge: KnowledgeService | None = None) -> None:
    desk = _Desk(settings, session_scope, knowledge)
    for register in (_register_goals, _register_tasks, _register_task_links, _register_plans):
        register(app, desk, control_auth)
    _register_overviews(app, settings, control_auth=control_auth, session_scope=session_scope)
    register_request_routes(app, settings, control_auth=control_auth, session_scope=session_scope, knowledge=knowledge)


def _register_goals(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get(GOALS)
    def work_goals(project_id: UUID, _: ControlAuth) -> object:
        def _list() -> dict[str, Any]:
            with desk.session() as session:
                return {"goals": [goals.goal_view(item) for item in goals.list_goals(session, str(project_id))]}

        return run(_list)

    @app.post(GOALS)
    def work_goal_create(project_id: UUID, payload: goals.GoalCreate, _: ControlAuth) -> object:
        def _create() -> dict[str, Any]:
            with desk.session() as session:
                return {"goal": goals.goal_view(goals.create_goal(session, str(project_id), payload))}

        return run(_create)

    @app.get("/control/projects/{project_id}/goal-map")
    def work_goal_map(project_id: UUID, _: ControlAuth) -> object:
        def _map() -> dict[str, Any]:
            with desk.session() as session:
                return goal_map(session, str(project_id))

        return run(_map)

    @app.get(GOAL)
    def work_goal(project_id: UUID, goal_id: UUID, _: ControlAuth) -> object:
        return run(lambda: desk.page(str(project_id), str(goal_id)))

    @app.post(GOAL + "/edit")
    def work_goal_edit(project_id: UUID, goal_id: UUID, payload: goals.GoalEdit, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: goals.edit_goal(session, *ids, payload))

    @app.post(GOAL + "/confirm")
    def work_goal_confirm(project_id: UUID, goal_id: UUID, payload: goals.GoalConfirm, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: goals.confirm_goal(session, *ids, payload.expected_hash))

    @app.post(GOAL + "/archive")
    def work_goal_archive(project_id: UUID, goal_id: UUID, payload: goals.GoalConfirm, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: goals.archive_goal(session, *ids, payload.expected_hash))

    @app.post(GOAL + "/achieve")
    def work_goal_achieve(project_id: UUID, goal_id: UUID, payload: achievement.GoalAchieve, _: ControlAuth) -> object:
        """The person's own statement about their goal; it accepts no result."""
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: achievement.achieve_goal(session, *ids, payload))


def _register_tasks(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(GOAL + "/tasks")
    def work_task_create(project_id: UUID, goal_id: UUID, payload: tasks.TaskCreate, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.create_task(session, *ids, payload, desk.binder(ids[0])))

    @app.post(TASK + "/edit")
    def work_task_edit(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.TaskEdit,
                       _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.edit_task(session, *ids, str(task_id), payload,
                                                                    desk.binder(ids[0])))

    @app.post(TASK + "/move")
    def work_task_move(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.TaskMove,
                       _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.move_task(session, *ids, str(task_id), payload))

    @app.post(TASK + "/archive")
    def work_task_archive(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.TaskRevision,
                          _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.archive_task(session, *ids, str(task_id),
                                                                payload.expected_revision))

    @app.post(TASK + "/restore")
    def work_task_restore(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.TaskRevision,
                          _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.restore_task(session, *ids, str(task_id),
                                                                payload.expected_revision))


def _register_task_links(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(TASK + "/report")
    def work_task_report(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.TaskReport,
                         _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.report_task(session, *ids, str(task_id), payload))

    @app.post(TASK + "/dependencies")
    def work_dependency_add(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.DependencyAdd,
                            _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.add_dependency(session, *ids, str(task_id), payload.depends_on_id))

    @app.post(TASK + "/dependencies/remove")
    def work_dependency_remove(project_id: UUID, goal_id: UUID, task_id: UUID, payload: tasks.DependencyAdd,
                               _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: tasks.remove_dependency(session, *ids, str(task_id),
                                                                     payload.depends_on_id))


def _register_plans(app: FastAPI, desk: _Desk, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post(GOAL + "/plans")
    def work_plan_submit(project_id: UUID, goal_id: UUID, payload: plans.PlanSubmit, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)

        def _submit() -> dict[str, Any]:
            ready = bool(desk.ready_for(*ids))
            # Read before the transaction, as for a single work request: it is another database.
            version = scope_authority.read_current_scope_version(desk.settings, ids[0])
            with desk.session() as session:
                made = plans.submit(session, *ids, payload, scope_version=version, model_ready=ready)
            return {**made, **desk.page(*ids)}

        return run(_submit)

    @app.post(GOAL + "/plans/{plan_id}/start")
    def work_plan_start(project_id: UUID, goal_id: UUID, plan_id: UUID, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)

        def _start() -> dict[str, Any]:
            with desk.session() as session:
                started = plans.start(session, *ids, str(plan_id), settings=desk.settings)
            return {**started, **desk.page(*ids)}

        return run(_start)

    @app.post(GOAL + "/plans/{plan_id}/withdraw")
    def work_plan_withdraw(project_id: UUID, goal_id: UUID, plan_id: UUID, _: ControlAuth) -> object:
        ids = str(project_id), str(goal_id)
        return desk.changed(*ids, lambda session: plans.withdraw(session, *ids, str(plan_id)))


def _register_overviews(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory) -> None:
    """The pages over all projects: monitor, decisions, recovery, settings."""
    ControlAuth = Annotated[None, control_auth]

    def read(view: Callable[[Session, str | None], dict[str, Any]], project_id: UUID | None) -> dict[str, Any]:
        def _read() -> dict[str, Any]:
            with session_scope(settings) as session:
                return view(session, str(project_id) if project_id else None)

        return run(_read)

    @app.get("/control/runs")
    def work_runs(_: ControlAuth, project_id: UUID | None = None) -> object:
        driver = getattr(app.state, "pados_step_driver", None)
        seen = None if driver is None else driver.view()
        return read(lambda session, project: runs.list_runs(session, project, driver=seen), project_id)

    @app.get("/control/factory-runs")
    def work_factory_runs(_: ControlAuth) -> object:
        return run(lambda: factory_view.list_factory_runs(factory_view.factory_root()))

    @app.get("/control/factory-runs/{run_id}")
    def work_factory_run(run_id: str, _: ControlAuth) -> object:
        return run(lambda: {"run": factory_view.factory_run(factory_view.factory_root(), run_id)})

    @app.get("/control/decisions")
    def work_decisions(_: ControlAuth, project_id: UUID | None = None) -> object:
        return read(lambda session, chosen: decisions.decision_queue(session, factory_view.factory_root(), chosen),
                    project_id)

    @app.get("/control/recovery")
    def work_recovery(_: ControlAuth, project_id: UUID | None = None) -> object:
        return read(lambda session, chosen: recovery.recovery_items(session, factory_view.factory_root(), chosen),
                    project_id)

    @app.get("/control/settings")
    def work_settings(_: ControlAuth) -> object:
        return run(lambda: settings_page.settings_view(settings))

    @app.put("/control/settings/{key}")
    def work_setting_change(key: str, payload: settings_page.SettingChange, _: ControlAuth) -> object:
        """Control token only (see the module docstring)."""
        def _change() -> dict[str, Any]:
            with session_scope(settings) as session:
                settings_page.change_setting(session, key, payload)
            return settings_page.settings_view(settings)

        return run(_change)
