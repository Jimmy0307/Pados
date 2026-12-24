# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Planning data, board, links between projects, today and archiving, on PostgreSQL (rolled back)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.memory.service import bootstrap_project
from pados.work_management import goals, http, links, planning, planning_routes, project_admin, routes, tasks, today
from pados.work_management.board import planning_page
from pados.work_management.common import WorkRefused, load_goal
from pados.work_management.goals import GoalCreate
from pados.work_management.links import LinkAdd
from pados.work_management.planning import (
    GoalSchedule,
    MilestoneArchive,
    MilestoneCreate,
    MilestoneEdit,
    TaskPlanning,
)
from pados.work_management.project_admin import ProjectArchive, ProjectRename
from pados.work_management.tasks import TaskCreate, TaskEdit, TaskMove, TaskReport
from pados.work_management.workset import read_work
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk, refused  # noqa: F401
from tests.integration.test_work_overviews_postgres import started

DAY = date(2026, 12, 24)
TODAY = datetime.now(UTC).date()


def another(desk: Desk, tmp_path: Path, name: str = "Second", level: str = "internal") -> Desk:
    """A goal of another project."""
    root = tmp_path / name
    root.mkdir(parents=True)
    project = bootstrap_project(desk.session, name=f"{name}-{uuid4()}", root_path=root, classification=level)
    return beside(Desk(desk.session, project), f"Goal of {name}")


def beside(desk: Desk, objective: str) -> Desk:
    """Another goal of the same project."""
    made = goals.create_goal(desk.session, desk.project_id, GoalCreate(
        objective=objective, desired_outcomes=["Done"], success_criteria=["Seen"], idempotency_key=f"g-{uuid4()}"))
    return Desk(desk.session, desk.project_id, made.root_id)


def plan_task(desk: Desk, task: str, revision: int | None = None, **values: Any) -> None:
    row = desk.row(task)
    tasks.edit_task(desk.session, desk.project_id, desk.goal_id, task, TaskEdit(
        title=row["title"], work_kind=row["work_kind"], expected_revision=revision or row["revision"],
        planning=TaskPlanning(**values)))


def report(desk: Desk, task: str, done: bool = True) -> None:
    tasks.report_task(desk.session, desk.project_id, desk.goal_id, task,
                      TaskReport(done=done, expected_revision=desk.row(task)["revision"]))


def link(source: Desk, target: Desk, task: str | None = None, needed: str | None = None, kind: Any = "DEPENDS_ON") -> None:
    links.add_link(source.session, source.project_id, source.goal_id, LinkAdd(
        relation=kind, task_id=task, to_project_id=target.project_id, to_goal_id=target.goal_id, to_task_id=needed))


def shown(desk: Desk) -> dict[str, dict[str, Any]]:
    work = read_work(desk.session, [load_goal(desk.session, desk.project_id, desk.goal_id)])
    return {row["id"]: row for row in work.every_task()}


def views(desk: Desk) -> list[dict[str, Any]]:
    goal = load_goal(desk.session, desk.project_id, desk.goal_id)
    return links.link_views(links.load_links(desk.session, [goal]), {goal.root_id})


# --- dates, priority, milestone and owner -----------------------------------------------------------------------------
def test_planning_is_kept_beside_the_text_and_an_old_page_can_not_overwrite_it(desk: Desk) -> None:
    task = desk.add("Call", kind=None)
    assert (desk.row(task)["priority"], desk.row(task)["due_date"]) == ("NORMAL", None)
    plan_task(desk, task, start_date=DAY, due_date=DAY + timedelta(days=3), priority="HIGH", owner_label=" 小林 ")
    row = desk.row(task)
    assert (row["due_date"], row["priority"], row["owner_label"], row["revision"]) == (DAY + timedelta(days=3), "HIGH", "小林", 2)
    refused("TASK_CHANGED_SINCE_READ", lambda: plan_task(desk, task, revision=1))
    assert "TASK_PLANNED" in desk.events() and "TASK_EDITED" not in desk.events()


def test_an_edit_without_planning_leaves_the_dates(desk: Desk) -> None:
    task = desk.add("Call", kind=None)
    plan_task(desk, task, due_date=DAY)
    tasks.edit_task(desk.session, desk.project_id, desk.goal_id, task, TaskEdit(title="Phone", expected_revision=2))
    assert (desk.row(task)["title"], desk.row(task)["due_date"]) == ("Phone", DAY)


def test_a_new_date_keeps_a_report_and_a_new_text_does_not(desk: Desk) -> None:
    task = desk.add("Call", kind=None)
    report(desk, task)
    plan_task(desk, task, due_date=DAY)
    assert desk.states()[task]["state"] == "DONE"
    tasks.edit_task(desk.session, desk.project_id, desk.goal_id, task, TaskEdit(
        title="Phone", expected_revision=desk.row(task)["revision"]))
    assert desk.states()[task]["state"] == "READY"


def test_a_date_does_not_make_a_submitted_plan_old(desk: Desk) -> None:
    desk.confirm()
    task = desk.add("Check links")
    before = desk.preview()["digest"]
    plan_task(desk, task, due_date=DAY, priority="URGENT")
    assert desk.preview()["digest"] == before


@pytest.mark.parametrize(("values", "code"), [
    ({"start_date": DAY, "due_date": DAY - timedelta(days=1)}, "PLANNING_DATES_REVERSED"),
    ({"due_date": date(1900, 1, 1)}, "PLANNING_DATE_INVALID"),
    ({"owner_label": "x" * 61}, "PLANNING_OWNER_INVALID")])
def test_values_that_can_not_be_kept_are_refused(desk: Desk, values: dict[str, Any], code: str) -> None:
    task = desk.add("Call", kind=None)
    refused(code, lambda: plan_task(desk, task, **values))


def test_milestones_belong_to_one_project_and_an_archived_one_can_be_kept_but_not_chosen(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    key = MilestoneCreate(title="Beta", due_date=DAY, idempotency_key="m-1")
    stone = planning.create_milestone(desk.session, desk.project_id, key)
    assert planning.create_milestone(desk.session, desk.project_id, key) == stone
    foreign = other.add("Call", kind=None)
    refused("MILESTONE_NOT_FOUND", lambda: plan_task(other, foreign, milestone_id=stone))
    first, second = desk.add("One", kind=None), desk.add("Two", kind=None)
    plan_task(desk, first, milestone_id=stone)
    planning.edit_milestone(desk.session, desk.project_id, stone, MilestoneEdit(title="Beta 2", expected_revision=1))
    refused("MILESTONE_CHANGED_SINCE_READ", lambda: planning.archive_milestone(
        desk.session, desk.project_id, stone, MilestoneArchive(archived=True, expected_revision=1)))
    planning.archive_milestone(desk.session, desk.project_id, stone, MilestoneArchive(archived=True, expected_revision=2))
    plan_task(desk, first, milestone_id=stone, priority="LOW")
    refused("MILESTONE_NOT_FOUND", lambda: plan_task(desk, second, milestone_id=stone))


def test_the_dates_of_a_goal_have_their_own_revision(desk: Desk) -> None:
    def plan(revision: int, due: date | None) -> None:
        planning.schedule_goal(desk.session, desk.project_id, desk.goal_id,
                               GoalSchedule(due_date=due, expected_revision=revision))

    plan(0, DAY)
    refused("GOAL_SCHEDULE_CHANGED_SINCE_READ", lambda: plan(0, None))
    plan(1, None)
    assert planning.schedules(desk.session, [desk.goal_id])[desk.goal_id]["revision"] == 2


# --- board and timeline -----------------------------------------------------------------------------------------------
def cards(desk: Desk) -> dict[str, dict[str, Any]]:
    return {card["title"]: card for goal in planning_page(desk.session, desk.project_id)["goals"] for card in goal["tasks"]}


def test_the_board_offers_only_what_the_service_does(desk: Desk) -> None:
    desk.add("Check links")
    manual = desk.add("Call", kind=None)
    parent = desk.add("Parent", kind=None)
    desk.add("Child", parent, kind=None)
    found = cards(desk)
    assert all(move["action"] is None for move in found["Check links"]["moves"].values())
    assert found["Check links"]["moves"]["DONE"]["reason"] == "MOVE_DONE_COMES_FROM_A_RUN"
    assert found["Call"]["moves"]["DONE"]["action"] == "REPORT_DONE"
    assert found["Call"]["moves"]["RUNNING"]["reason"] == "MOVE_PADOS_DOES_NOT_RUN_THIS"
    assert {move["reason"] for move in found["Parent"]["moves"].values()} == {"MOVE_COUNTED_FROM_SUBTASKS"}
    report(desk, manual)
    assert cards(desk)["Call"]["moves"]["READY"]["action"] == "WITHDRAW_REPORT"


def test_every_offered_move_is_really_permitted_and_leads_there(desk: Desk) -> None:
    """The board explains, the service decides: the two must agree for every card."""
    needed = desk.add("Needed", kind=None)
    waiting = desk.add("Waiting", kind=None)
    desk.needs(waiting, needed)
    desk.add("Check links")
    for title in ("Needed", "Waiting", "Check links"):
        for target, move in cards(desk)[title]["moves"].items():
            card = cards(desk)[title]
            if move["action"]:
                report(desk, card["id"], done=move["action"] == "REPORT_DONE")
                assert cards(desk)[title]["state"] == target
                report(desk, card["id"], done=False)
            elif target == "DONE":
                refused("TASK_STATE_COMES_FROM_EXECUTION", lambda task=card["id"]: report(desk, task))


def test_a_report_that_is_taken_back_leads_to_the_state_the_dependencies_give(desk: Desk) -> None:
    needed, task = desk.add("Needed", kind=None), desk.add("Task", kind=None)
    desk.needs(task, needed)
    report(desk, task)
    moves = cards(desk)["Task"]["moves"]
    assert (moves["BLOCKED"]["action"], moves["READY"]["reason"]) == ("WITHDRAW_REPORT", "MOVE_WAITS_FOR_OTHER_WORK")


def test_conflicts_name_a_due_date_before_a_prerequisite_a_milestone_and_the_goal(desk: Desk) -> None:
    late, early = desk.add("Late", kind=None), desk.add("Early", kind=None)
    desk.needs(early, late)
    stone = planning.create_milestone(desk.session, desk.project_id, MilestoneCreate(
        title="Beta", due_date=DAY + timedelta(days=5), idempotency_key="m"))
    plan_task(desk, early, due_date=DAY)
    plan_task(desk, late, due_date=DAY + timedelta(days=9), milestone_id=stone)
    planning.schedule_goal(desk.session, desk.project_id, desk.goal_id,
                           GoalSchedule(due_date=DAY + timedelta(days=8), expected_revision=0))
    found = {(item["code"], item["task_id"], item["other"]) for item in planning_page(desk.session, desk.project_id)["conflicts"]}
    assert found == {("DUE_BEFORE_PREREQUISITE", early, "Late"), ("DUE_AFTER_MILESTONE", late, "Beta"),
                     ("DUE_AFTER_GOAL", late, None)}
    report(desk, late)
    assert planning_page(desk.session, desk.project_id)["conflicts"] == []


# --- links between projects -------------------------------------------------------------------------------------------
def test_a_link_blocks_readiness_until_the_other_task_is_done_and_shows_on_both_sides(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    task, needed = desk.add("Publish", kind=None), other.add("Print", kind=None)
    link(desk, other, task, needed)
    link(desk, other, task, needed)  # the same again changes nothing
    assert (shown(desk)[task]["state"], len(shown(desk)[task]["waiting_outside"])) == ("BLOCKED", 1)
    (out,), (into,) = views(desk), views(other)
    assert (out["direction"], out["title"], out["finished"]) == ("OUT", "Print", False)
    assert (into["direction"], into["title"]) == ("IN", "Publish")
    report(other, needed)
    assert shown(desk)[task]["state"] == "READY"


def test_a_goal_that_waits_holds_all_its_tasks_and_they_stay_out_of_the_plan(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    needed = other.add("Print", kind=None)
    desk.confirm()
    task = desk.add("Check links")
    link(desk, other)
    assert shown(desk)[task]["state"] == "BLOCKED"
    assert [(row["task_id"], row["reason"]) for row in desk.preview()["left_out"]] == [(task, "WAITS_FOR_ANOTHER_GOAL")]
    report(other, needed)
    assert [row["task_id"] for row in desk.preview()["steps"]] == [task]


def test_a_related_link_blocks_nothing_and_either_side_can_remove_it(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    task = desk.add("Publish", kind=None)
    link(desk, other, task, kind="RELATED_TO")
    assert shown(desk)[task]["state"] == "READY"
    links.remove_link(desk.session, other.project_id, other.goal_id, views(other)[0]["id"])
    assert views(desk) == [] and "ITEM_LINK_REMOVED" in desk.events()


def test_circles_over_projects_are_refused_wherever_they_are_closed(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    first, second = desk.add("A", kind=None), desk.add("B", kind=None)
    far, near = other.add("X", kind=None), other.add("Y", kind=None)
    link(desk, other, first, far)
    link(other, desk, near, second)
    # A waits for X, Y waits for B. X -> Y and B -> A would close it: each of the two is fine alone.
    desk.needs(second, first)
    found = refused("TASK_DEPENDENCY_CYCLE", lambda: other.needs(far, near))
    assert "→" in found.detail
    refused("TASK_DEPENDENCY_CYCLE", lambda: link(other, desk))  # the whole goal would wait for its own waiter
    refused("TASK_DEPENDENCY_CYCLE", lambda: tasks.move_task(
        desk.session, other.project_id, other.goal_id, near, TaskMove(parent_id=far, position=0, expected_revision=1)))


def test_a_direct_circle_of_two_goals_is_refused(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    link(desk, other)
    refused("TASK_DEPENDENCY_CYCLE", lambda: link(other, desk))
    link(other, desk, kind="RELATED_TO")


def test_a_circle_over_three_goals_is_refused(desk: Desk, tmp_path: Path) -> None:
    second, third = another(desk, tmp_path), beside(desk, "Third")
    link(desk, second)
    link(second, third)
    refused("TASK_DEPENDENCY_CYCLE", lambda: link(third, desk))


def test_a_higher_classification_is_not_named_on_the_other_side(desk: Desk, tmp_path: Path) -> None:
    hidden = another(desk, tmp_path, "Hidden", level="restricted")
    task, needed = desk.add("Publish", kind=None), hidden.add("Secret step", kind=None)
    plan_task(desk, task, due_date=DAY)
    plan_task(hidden, needed, due_date=DAY + timedelta(days=4))
    link(desk, hidden, task, needed)
    (out,), (into,) = views(desk), views(hidden)
    assert out["withheld"] and all(out[key] is None for key in ("title", "project_name", "project_id", "goal_id", "task_id",
                                                                "due_date"))
    assert (into["withheld"], into["title"]) == (False, "Publish")
    page = str(planning_page(desk.session, desk.project_id))
    assert "Secret step" not in page and "Hidden" not in page and str(hidden.project_id) not in page
    assert "Secret step" not in str(goals.goal_history(desk.session, load_goal(desk.session, desk.project_id, desk.goal_id)))
    cycle = refused("TASK_DEPENDENCY_CYCLE", lambda: link(hidden, desk, needed, task))
    assert "Publish" in cycle.detail


def test_a_refusal_does_not_name_an_item_of_a_higher_classification(desk: Desk, tmp_path: Path) -> None:
    hidden = another(desk, tmp_path, "Hidden", level="restricted")
    task, needed = desk.add("Publish", kind=None), hidden.add("Secret step", kind=None)
    link(hidden, desk, needed, task)
    cycle = refused("TASK_DEPENDENCY_CYCLE", lambda: link(desk, hidden, task, needed))
    held = refused("TASK_HAS_DEPENDENTS", lambda: tasks.archive_task(
        desk.session, desk.project_id, desk.goal_id, task, 1))
    assert "Secret step" not in cycle.detail + held.detail and "•••" in cycle.detail and "•••" in held.detail


def test_links_are_refused_inside_one_goal_to_unknown_items_and_to_closed_goals(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    foreign = other.add("Print", kind=None)
    refused("LINK_NEEDS_ANOTHER_GOAL", lambda: link(desk, desk))
    refused("TASK_NOT_FOUND", lambda: link(desk, other, foreign))
    refused("GOAL_NOT_FOUND", lambda: link(desk, Desk(desk.session, desk.project_id, other.goal_id)))
    refused("LINK_NOT_FOUND", lambda: links.remove_link(desk.session, desk.project_id, desk.goal_id, str(uuid4())))


# --- rename, archive and restore --------------------------------------------------------------------------------------
def name_of(desk: Desk) -> str:
    return str(desk.session.execute(text("SELECT name FROM projects WHERE id = CAST(:p AS uuid)"),
                                    {"p": desk.project_id}).scalar_one())


def rename(desk: Desk, name: str, expected: str | None = None) -> dict[str, Any]:
    return project_admin.rename_project(desk.session, desk.project_id, ProjectRename(
        name=name, expected_name=expected or name_of(desk)))


def test_a_project_is_renamed_without_moving_its_folder(desk: Desk, tmp_path: Path) -> None:
    other, before = another(desk, tmp_path), name_of(desk)
    folder = desk.session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:p AS uuid)"),
                                  {"p": desk.project_id}).scalar_one()
    assert rename(desk, f"新名稱 {before[-8:]}")["name"] == f"新名稱 {before[-8:]}"
    assert folder == desk.session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:p AS uuid)"),
                                          {"p": desk.project_id}).scalar_one()
    refused("PROJECT_CHANGED_SINCE_READ", lambda: rename(desk, "Else", expected=before))
    refused("PROJECT_NAME_TAKEN", lambda: rename(desk, name_of(other).upper()))


def archive(desk: Desk) -> None:
    project_admin.archive_project(desk.session, desk.project_id, ProjectArchive(expected_name=name_of(desk)))


def test_an_archived_project_is_read_only_until_it_is_restored(desk: Desk) -> None:
    task = desk.add("Call", kind=None)
    archive(desk)
    for act in (lambda: desk.add("More"), lambda: report(desk, task), lambda: beside(desk, "New goal"), desk.confirm,
                lambda: rename(desk, "Else"),
                lambda: planning.create_milestone(desk.session, desk.project_id,
                                                  MilestoneCreate(title="M", idempotency_key="m"))):
        refused("PROJECT_IS_ARCHIVED", act)
    assert shown(desk)[task]["title"] == "Call"
    project_admin.restore_project(desk.session, desk.project_id, ProjectArchive(expected_name=name_of(desk)))
    report(desk, task)


def test_a_project_with_running_work_can_not_be_archived(desk: Desk) -> None:
    started(desk)
    refused("PROJECT_HAS_ACTIVE_RUN", lambda: archive(desk))


# --- today ------------------------------------------------------------------------------------------------------------
def overview(desk: Desk) -> dict[str, Any]:
    """The whole overview, with only the projects of this test."""
    return today.today_view(desk.session, None, TODAY)


def of(items: list[dict[str, Any]], *desks: Desk) -> list[dict[str, Any]]:
    return [item for item in items if item["project_id"] in {desk.project_id for desk in desks}]


def test_today_goes_over_all_projects_and_leaves_archived_ones_out(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    late, soon = desk.add("Late", kind=None), other.add("Soon", kind=None)
    waiting = other.add("Waiting", kind=None)
    link(other, desk, waiting, late)
    plan_task(desk, late, due_date=TODAY - timedelta(days=2))
    plan_task(other, soon, due_date=TODAY + timedelta(days=6))
    page = overview(desk)
    assert [item["title"] for item in of(page["overdue"], desk, other)] == ["Late"]
    assert [item["title"] for item in of(page["due_soon"], desk, other)] == ["Soon"]
    (blocked,) = of(page["blocked"], desk, other)
    assert blocked["waiting_outside"][0]["title"] == "Late"
    (first, second) = of(page["suggested"], desk, other)
    assert [reason["code"] for reason in first["reasons"]] == ["OVERDUE", "UNLOCKS"] and second["title"] == "Soon"
    assert {(row["done"], row["total"]) for row in of(page["goals"], desk, other)} == {(0, 1), (0, 2)}
    archive(desk)
    assert of(overview(desk)["overdue"], desk) == [] and of(overview(desk)["suggested"], desk) == []


def test_today_shows_a_waiting_decision_first_and_a_live_run(desk: Desk) -> None:
    desk.confirm()
    desk.add("Check links")
    plan_id = desk.submit()
    late = desk.add("Call", kind=None)
    plan_task(desk, late, due_date=TODAY - timedelta(days=1))
    page = overview(desk)
    assert [item["kind"] for item in of(page["suggested"], desk)][:2] == ["DECISION", "TASK"]
    desk.approve(plan_id)
    loop_id = desk.start(plan_id)
    assert [row["id"] for row in of(overview(desk)["running"], desk)] == [loop_id]


def test_only_a_day_that_is_today_somewhere_is_accepted() -> None:
    assert today.day_of_person(TODAY) == TODAY
    with pytest.raises(WorkRefused):
        today.day_of_person(TODAY - timedelta(days=3))


# --- routes -----------------------------------------------------------------------------------------------------------
@pytest.fixture
def client(desk: Desk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setattr(http, "model_ready", lambda _settings, _project_id: False)
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "pados.env"))
    app = FastAPI()

    @contextmanager
    def shared(_settings: Any) -> Iterator[Session]:
        with desk.session.begin_nested():
            yield desk.session

    auth, settings = Depends(lambda: None), SimpleNamespace(product_workspace_root=str(tmp_path))
    routes.register_work_routes(app, settings, control_auth=auth, session_scope=shared)
    planning_routes.register_planning_routes(app, settings, control_auth=auth, session_scope=shared)
    return TestClient(app)


def test_the_planning_pages_over_http(desk: Desk, client: TestClient, tmp_path: Path) -> None:
    other = another(desk, tmp_path)
    root, task = f"/control/projects/{desk.project_id}", desk.add("Publish", kind=None)
    goal = f"{root}/goals/{desk.goal_id}"
    page = client.post(f"{goal}/schedule", json={"due_date": "2026-12-31", "expected_revision": 0}).json()
    assert page["schedule"]["due_date"] == "2026-12-31"
    stones = client.post(f"{root}/milestones", json={"title": "Beta", "idempotency_key": "m"}).json()["milestones"]
    assert [row["title"] for row in stones] == ["Beta"]
    page = client.post(f"{goal}/links", json={"relation": "DEPENDS_ON", "task_id": task, "to_project_id": other.project_id,
                                              "to_goal_id": other.goal_id}).json()
    assert page["tasks"][0]["state"] == "BLOCKED" and page["links"][0]["title"] == "Goal of Second"
    assert client.get(f"{root}/goal-map").json()["goals"][0]["links"][0]["own_task_id"] == task
    assert client.get(f"{root}/planning").json()["goals"][0]["tasks"][0]["moves"]["DONE"]["action"] == "REPORT_DONE"
    page = client.post(f"{goal}/links/remove", json={"link_id": page["links"][0]["id"]}).json()
    assert page["links"] == [] and page["tasks"][0]["state"] == "READY"
    assert client.get("/control/today", params={"day": "2001-01-01"}).status_code == 422
    assert client.get("/control/today").json()["authority"] == "PROJECTION_ONLY"


def test_unknown_projects_are_not_found(client: TestClient) -> None:
    root = f"/control/projects/{uuid4()}"
    assert client.get(f"{root}/planning").status_code == 404
    assert client.post(f"{root}/archive", json={"expected_name": "x"}).status_code == 404
    assert client.post(f"{root}/milestones", json={"title": "x", "idempotency_key": "k"}).status_code == 404
    assert client.get("/control/search", params={"q": "x", "project_id": str(uuid4())}).status_code == 404


def test_a_task_made_with_planning_replays_only_with_the_same_planning(desk: Desk) -> None:
    def add(due: date) -> str:
        return str(tasks.create_task(desk.session, desk.project_id, desk.goal_id, TaskCreate(
            title="Call", idempotency_key="same", planning=TaskPlanning(due_date=due)))["id"])

    first = add(DAY)
    assert add(DAY) == first and desk.row(first)["due_date"] == DAY
    with pytest.raises(WorkRefused):
        add(DAY + timedelta(days=1))
