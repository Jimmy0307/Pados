# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Goals, tasks, dependencies and the governed plan of the web work loop, on PostgreSQL.

Uses the D1 fixture (PADOS_RC2_APPROVAL_BINDING_TEST_DATABASE_URL); every test is one rolled-back transaction.
"""
from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.loop import scope_authority
from pados.loop import service as loop_service
from pados.work_kinds import kept_plan
from pados.work_management import goals, plan_text, plans, tasks
from pados.work_management.common import WorkRefused, load_goal
from pados.work_management.decisions import decision_queue
from pados.work_management.goals import GoalCreate, GoalEdit
from pados.work_management.plan_records import goal_plans
from pados.work_management.plans import PlanSubmit
from pados.work_management.states import run_marks, task_states
from pados.work_management.tasks import TaskCreate, TaskEdit, TaskMove, TaskReport
from pados.worker.probes import markdown_references
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401


@dataclass
class Desk:
    """One person working on one goal of one project."""

    session: Session
    project_id: str
    goal_id: str = ""

    def goal(self) -> dict[str, Any]:
        return goals.goal_view(load_goal(self.session, self.project_id, self.goal_id))

    def add(self, title: str, parent: str | None = None, kind: Any = "CHECK_LINKS", **change: Any) -> str:
        row = tasks.create_task(self.session, self.project_id, self.goal_id, TaskCreate(
            title=title, parent_id=parent, work_kind=kind, idempotency_key=f"t-{uuid4()}", **change))
        return str(row["id"])

    def needs(self, task: str, needed: str) -> None:
        tasks.add_dependency(self.session, self.project_id, self.goal_id, task, needed)

    def row(self, task: str) -> dict[str, Any]:
        lineage = load_goal(self.session, self.project_id, self.goal_id)
        return next(item for item in tasks.load_tasks(self.session, lineage, archived=True) if item["id"] == task)

    def states(self) -> dict[str, dict[str, Any]]:
        lineage = load_goal(self.session, self.project_id, self.goal_id)
        found = tasks.load_tasks(self.session, lineage)
        graph = tasks.build_graph(found, tasks.load_dependencies(self.session, lineage))
        return task_states(found, graph, run_marks(found, goal_plans(self.session, lineage)))

    def order(self, parent: str | None = None) -> list[str]:
        lineage = load_goal(self.session, self.project_id, self.goal_id)
        return [item["title"] for item in tasks.load_tasks(self.session, lineage) if item["parent_id"] == parent]

    def confirm(self) -> None:
        goals.confirm_goal(self.session, self.project_id, self.goal_id, self.goal()["content_hash"])

    def preview(self, model_ready: bool = False) -> dict[str, Any]:
        return plans.preview(self.session, self.project_id, self.goal_id, model_ready=model_ready)

    def submit(self, key: str = "p-1") -> str:
        return str(plans.submit(self.session, self.project_id, self.goal_id, PlanSubmit(
            expected_digest=self.preview()["digest"], idempotency_key=key), scope_version=0,
            model_ready=False)["plan_id"])

    def plan(self, plan_id: str) -> dict[str, Any]:
        lineage = load_goal(self.session, self.project_id, self.goal_id)
        row = next(item for item in goal_plans(self.session, lineage) if str(item["id"]) == plan_id)
        return plans.plan_view(lineage, row)

    def approve(self, plan_id: str) -> None:
        approval = self.plan(plan_id)["approval"]
        control_service.decide_approval(self.session, approval["id"], version=approval["version"], status="APPROVED",
                                        reason="", idempotency_key=f"ok-{uuid4()}")

    def start(self, plan_id: str) -> str:
        return str(plans.start(self.session, self.project_id, self.goal_id, plan_id,
                               settings=SimpleNamespace())["loop_id"])

    def events(self) -> list[str]:
        return [row["event_type"] for row in goals.goal_history(
            self.session, load_goal(self.session, self.project_id, self.goal_id))]


@pytest.fixture
def desk(session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda _settings, _project_id: 0)
    made = Desk(session, _project(session, tmp_path / "ws"))
    created = goals.create_goal(session, made.project_id, GoalCreate(
        objective="Keep the guide readable", desired_outcomes=["No broken links"],
        success_criteria=["Every link resolves"], idempotency_key=f"g-{uuid4()}"))
    made.goal_id = created.root_id
    return made


def refused(code: str, act: Callable[[], object]) -> WorkRefused:
    with pytest.raises(WorkRefused) as raised:
        act()
    assert raised.value.code == code
    return raised.value


def edit(desk: Desk, objective: str, expected: str | None = None) -> None:
    now = desk.goal()
    goals.edit_goal(desk.session, desk.project_id, desk.goal_id, GoalEdit(
        objective=objective, desired_outcomes=now["desired_outcomes"], success_criteria=now["success_criteria"],
        expected_hash=expected or now["content_hash"]))


# --- goals ------------------------------------------------------------------------------------------------------------
def test_a_draft_goal_is_edited_in_place_and_an_old_page_can_not_overwrite_it(desk: Desk) -> None:
    first = desk.goal()
    edit(desk, "Keep the guide readable and short")
    after = desk.goal()
    assert (after["id"], after["version"], after["status"]) == (first["id"], 1, "DRAFT")
    assert after["content_hash"] != first["content_hash"]
    refused("GOAL_CHANGED_SINCE_READ", lambda: edit(desk, "From an old page", first["content_hash"]))
    edit(desk, "Keep the guide readable")  # back to the first text: a new revision, not the old token again
    assert desk.goal()["content_hash"] not in {first["content_hash"], after["content_hash"]}
    history = goals.goal_history(desk.session, load_goal(desk.session, desk.project_id, desk.goal_id))
    edits = [row["payload"] for row in history if row["event_type"] == "PROJECT_GOAL_EDITED"]
    assert [item["after"]["objective"] for item in edits] == ["Keep the guide readable",
                                                              "Keep the guide readable and short"]


def test_a_confirmed_goal_never_changes_and_a_new_version_replaces_it_only_when_confirmed(desk: Desk) -> None:
    task = desk.add("Check links")
    desk.confirm()
    confirmed = desk.goal()
    approval = desk.session.execute(text("SELECT status, subject_kind, proposal_hash FROM control_approvals WHERE "
                                         "project_id = CAST(:p AS uuid)"), {"p": desk.project_id}).one()
    assert tuple(approval) == ("APPROVED", None, confirmed["content_hash"])  # it can not route work
    edit(desk, "Keep both guides readable")
    draft = desk.goal()
    assert (draft["version"], draft["status"], draft["confirmed_version"]) == (2, "DRAFT", 1)
    assert [row["status"] for row in draft["versions"]] == ["APPROVED", "DRAFT"]
    assert draft["versions"][0]["objective"] == "Keep the guide readable"
    desk.confirm()
    assert [row["status"] for row in desk.goal()["versions"]] == ["SUPERSEDED", "APPROVED"]
    assert desk.row(task)["title"] == "Check links"  # the tasks stay with the goal


def test_withdrawing_a_draft_version_keeps_the_confirmed_one_and_editing_again_works(desk: Desk) -> None:
    desk.confirm()
    for objective in ("Second text", "Third text"):
        edit(desk, objective)
        goals.archive_goal(desk.session, desk.project_id, desk.goal_id, desk.goal()["content_hash"])
        assert (desk.goal()["version"], desk.goal()["status"], desk.goal()["closed"]) == (1, "APPROVED", False)
    goals.archive_goal(desk.session, desk.project_id, desk.goal_id, desk.goal()["content_hash"])
    assert desk.goal()["closed"] is True
    refused("GOAL_IS_CLOSED", lambda: desk.add("too late"))


def test_a_second_goal_is_its_own_entry_and_a_goal_of_another_project_is_not_found(desk: Desk,
                                                                                   tmp_path: Path) -> None:
    goals.create_goal(desk.session, desk.project_id, GoalCreate(
        objective="Another", desired_outcomes=["x"], success_criteria=["y"], idempotency_key=f"g-{uuid4()}"))
    desk.confirm()
    edit(desk, "A new version while another goal exists")  # version numbers are unique per project
    listed = goals.list_goals(desk.session, desk.project_id)
    assert [goals.goal_view(item)["objective"] for item in listed] == ["Another",
                                                                      "A new version while another goal exists"]
    other = _project(desk.session, tmp_path / "other")
    refused("GOAL_NOT_FOUND", lambda: load_goal(desk.session, other, desk.goal_id))


@pytest.mark.parametrize(("change", "code"), [
    ({"objective": "  "}, "GOAL_OBJECTIVE_INVALID"), ({"objective": "x" * 501}, "GOAL_OBJECTIVE_INVALID"),
    ({"success_criteria": [" "]}, "GOAL_CRITERIA_INVALID"), ({"desired_outcomes": []}, "GOAL_OUTCOMES_INVALID"),
    ({"objective": "bad\u202etext"}, "GOAL_OBJECTIVE_INVALID"),
])
def test_goal_text_is_checked(desk: Desk, change: dict[str, Any], code: str) -> None:
    base = {"objective": "x", "desired_outcomes": ["x"], "success_criteria": ["x"], "idempotency_key": "k"}
    refused(code, lambda: goals.create_goal(desk.session, desk.project_id, GoalCreate(**{**base, **change})))


# --- tasks ------------------------------------------------------------------------------------------------------------
def test_tasks_are_created_edited_ordered_and_moved_with_a_history(desk: Desk) -> None:
    first, second, third = (desk.add(name) for name in ("one", "two", "three"))
    child = desk.add("child", parent=first)
    assert desk.order() == ["one", "two", "three"]
    tasks.move_task(desk.session, desk.project_id, desk.goal_id, third, TaskMove(position=0, expected_revision=1))
    assert desk.order() == ["three", "one", "two"]
    refused("TASK_CHANGED_SINCE_READ", lambda: tasks.move_task(
        desk.session, desk.project_id, desk.goal_id, third, TaskMove(position=2, expected_revision=1)))
    tasks.move_task(desk.session, desk.project_id, desk.goal_id, second,
                    TaskMove(parent_id=first, position=0, expected_revision=1))
    assert desk.order() == ["three", "one"] and desk.order(first) == ["two", "child"]
    refused("TASK_MOVE_INTO_ITSELF", lambda: tasks.move_task(
        desk.session, desk.project_id, desk.goal_id, first, TaskMove(parent_id=child, position=0, expected_revision=1)))
    tasks.edit_task(desk.session, desk.project_id, desk.goal_id, child,
                    TaskEdit(title="child, new text", work_kind="CHECK_LINKS", expected_revision=1))
    assert desk.row(child)["revision"] == 2
    assert desk.events()[:2] == ["TASK_EDITED", "TASK_MOVED"]


def test_a_create_is_replayed_by_key_and_the_same_key_with_other_text_conflicts(desk: Desk) -> None:
    def create(title: str) -> dict[str, Any]:
        return tasks.create_task(desk.session, desk.project_id, desk.goal_id,
                                 TaskCreate(title=title, idempotency_key="same"))

    assert create("one")["id"] == create("one")["id"]
    refused("TASK_IDEMPOTENCY_CONTENT_CONFLICT", lambda: create("other"))
    assert desk.order() == ["one"]


def test_archiving_takes_the_subtasks_and_is_refused_while_another_task_waits(desk: Desk) -> None:
    parent = desk.add("parent")
    child, waits = desk.add("child", parent=parent), desk.add("waits")
    desk.needs(waits, child)
    archive = lambda: tasks.archive_task(desk.session, desk.project_id, desk.goal_id, parent, 1)  # noqa: E731
    assert refused("TASK_HAS_DEPENDENTS", archive).detail == "waits"
    tasks.remove_dependency(desk.session, desk.project_id, desk.goal_id, waits, child)
    archive()
    assert desk.order() == ["waits"]
    tasks.restore_task(desk.session, desk.project_id, desk.goal_id, child, 2)
    assert desk.order() == ["waits", "child"]  # its parent is still archived


def test_only_a_manual_task_can_be_reported_and_an_edit_takes_the_report_back(desk: Desk) -> None:
    runs, manual = desk.add("runs"), desk.add("by hand", kind=None)
    report = TaskReport(done=True, expected_revision=1)
    refused("TASK_STATE_COMES_FROM_EXECUTION",
            lambda: tasks.report_task(desk.session, desk.project_id, desk.goal_id, runs, report))
    tasks.report_task(desk.session, desk.project_id, desk.goal_id, manual, report)
    assert (desk.states()[manual]["state"], desk.states()[manual]["source"]) == ("DONE", "PERSON")
    tasks.edit_task(desk.session, desk.project_id, desk.goal_id, manual,
                    TaskEdit(title="something else", expected_revision=2))
    assert desk.states()[manual]["state"] == "READY"


# --- dependencies -----------------------------------------------------------------------------------------------------
def test_dependencies_block_and_a_cycle_is_refused_with_the_names(desk: Desk) -> None:
    first, second, third = (desk.add(name) for name in ("one", "two", "three"))
    desk.needs(second, first)
    desk.needs(third, second)
    desk.needs(third, second)  # again: nothing changes
    refusal = refused("TASK_DEPENDENCY_CYCLE", lambda: desk.needs(first, third))
    assert set(refusal.detail.split(" → ")) == {"one", "two", "three"}
    refused("TASK_DEPENDENCY_CYCLE", lambda: desk.needs(first, first))
    assert desk.states()[third]["waiting_for"] == [second]
    count = desk.session.execute(text("SELECT count(*) FROM project_task_draft_dependencies WHERE project_goal_id = "
                                      "CAST(:g AS uuid)"), {"g": desk.goal_id}).scalar_one()
    assert count == 2


def test_moving_a_task_can_not_create_a_cycle(desk: Desk) -> None:
    parent, task = desk.add("parent"), desk.add("task")
    desk.needs(parent, task)
    refused("TASK_DEPENDENCY_CYCLE", lambda: tasks.move_task(
        desk.session, desk.project_id, desk.goal_id, task, TaskMove(parent_id=parent, position=0, expected_revision=1)))


def test_a_task_of_another_goal_or_project_can_not_be_a_dependency(desk: Desk, tmp_path: Path) -> None:
    mine = desk.add("mine")

    def foreign(project_id: str) -> str:
        made = goals.create_goal(desk.session, project_id, GoalCreate(
            objective="o", desired_outcomes=["x"], success_criteria=["y"], idempotency_key=f"g-{uuid4()}"))
        return Desk(desk.session, project_id, made.root_id).add("secret title")

    other_goal, other_project = foreign(desk.project_id), foreign(_project(desk.session, tmp_path / "other"))
    refused("TASK_DEPENDENCY_CROSS_GOAL", lambda: desk.needs(mine, other_goal))
    refusal = refused("TASK_DEPENDENCY_CROSS_PROJECT", lambda: desk.needs(mine, other_project))
    assert refusal.detail == ""  # the other project's text is not told
    refused("TASK_NOT_FOUND", lambda: desk.needs(mine, str(uuid4())))
    with pytest.raises(IntegrityError), desk.session.begin_nested():  # and the database refuses it by itself
        desk.session.execute(text("INSERT INTO project_task_draft_dependencies(project_goal_id, task_id, "
                                  "depends_on_id) VALUES (CAST(:g AS uuid), CAST(:a AS uuid), CAST(:b AS uuid))"),
                             {"g": desk.goal_id, "a": mine, "b": other_project})


# --- plans ------------------------------------------------------------------------------------------------------------
def test_a_plan_needs_a_confirmed_goal_and_something_to_run(desk: Desk) -> None:
    desk.add("by hand", kind=None)
    assert desk.preview()["refusal"] == "GOAL_NOT_CONFIRMED"
    desk.confirm()
    found = desk.preview()
    assert found["refusal"] == "PLAN_HAS_NO_STEPS" and found["left_out"][0]["reason"] == "DONE_BY_A_PERSON"


def test_a_plan_without_steps_names_the_real_reason(desk: Desk) -> None:
    """What the person can change comes first: a missing model, and not that there is nothing to run."""
    desk.confirm()
    manual, draft = desk.add("by hand", kind=None), desk.add("draft", kind="SUMMARIZE")
    desk.needs(draft, manual)
    assert desk.preview()["refusal"] == "LOCAL_MODEL_NOT_READY" and not desk.preview()["can_submit"]
    refused("LOCAL_MODEL_NOT_READY", desk.submit)


def test_the_preview_says_what_stays_out_and_why(desk: Desk) -> None:
    desk.confirm()
    manual, check, draft = desk.add("by hand", kind=None), desk.add("check"), desk.add("draft", kind="SUMMARIZE")
    waits = desk.add("after hand")
    desk.needs(waits, manual)
    found = desk.preview()
    assert [step["task_id"] for step in found["steps"]] == [check]
    assert {row["task_id"]: row["reason"] for row in found["left_out"]} == {
        manual: "DONE_BY_A_PERSON", draft: "LOCAL_MODEL_NOT_READY", waits: "WAITS_FOR_A_TASK_LEFT_OUT"}
    assert [step["task_id"] for step in desk.preview(model_ready=True)["steps"]] == [check, draft]


def _forty_long_steps(desk: Desk) -> dict[str, Any]:
    desk.confirm()
    for number in range(plans.STEPS_MAX):
        desk.add(f"step {number:02d} " + "t" * 120, description=f"{number:02d} " + "x" * 1990)
    plan_id = desk.submit()
    return desk.plan(plan_id)


def test_a_plan_of_forty_long_steps_is_kept_whole_and_the_request_names_it_by_digest(desk: Desk) -> None:
    view = _forty_long_steps(desk)
    assert len(view["steps"]) == 40 and len(view["text"]) > 80_000
    assert all(step["description"] in view["text"] for step in view["steps"])
    request = control_service.get_work_request(desk.session, view["request_id"])
    named = kept_plan.reference_in(str(request["body"]))
    assert named is not None and named["digest"] == view["digest"] and named["step_count"] == 40
    approval = control_service.get_approval(desk.session, view["approval"]["id"])
    summary = str(approval["proposal_summary"])
    assert view["digest"] in summary and "more steps; read the complete plan" in summary
    item = next(row for row in decision_queue(desk.session, None, desk.project_id)["items"] if row["kind"] == "PLAN")
    assert item["evidence"]["request_text"] == view["text"]  # the person who decides sees all of it


def test_a_kept_plan_starts_after_its_approval_and_not_when_a_byte_of_it_changed(desk: Desk) -> None:
    view = _forty_long_steps(desk)
    refused("PLAN_NOT_APPROVED", lambda: desk.start(view["id"]))
    desk.approve(view["id"])
    with desk.session.begin_nested() as attempt:
        desk.session.execute(text("UPDATE project_plans SET task_graph = jsonb_set(task_graph, '{steps,39,description}', "
                                  "'\"other\"') WHERE id = CAST(:id AS uuid)"), {"id": view["id"]})
        refused("PLAN_CONTENT_CHANGED", lambda: desk.start(view["id"]))
        attempt.rollback()
    loop_id = desk.start(view["id"])
    steps = desk.session.execute(text(
        "SELECT count(*) FROM task_plan_steps s JOIN task_loops l ON l.active_plan_id = s.task_plan_id "
        "WHERE l.id = CAST(:id AS uuid)"), {"id": loop_id}).scalar_one()
    assert steps == 40


def test_a_short_plan_still_carries_its_own_text(desk: Desk) -> None:
    desk.confirm()
    desk.add("short", description="read it")
    view = desk.plan(desk.submit())
    body = str(control_service.get_work_request(desk.session, view["request_id"])["body"])
    assert kept_plan.reference_in(body) is None and "read it" in json.loads(body)["request_text"]


def test_a_submitted_plan_waits_for_its_own_approval_and_can_not_start_before(desk: Desk) -> None:
    desk.confirm()
    first, second = desk.add("first"), desk.add("second")
    desk.needs(first, second)
    plan_id = desk.submit()
    view = desk.plan(plan_id)
    assert view["state"] == "WAITING_APPROVAL" and [step["task_id"] for step in view["steps"]] == [second, first]
    assert view["steps"][1]["depends_on"] == [1]
    assert desk.submit() == plan_id  # the same key is the same plan
    refused("PLAN_NOT_APPROVED", lambda: desk.start(plan_id))
    subject = control_service.get_approval(desk.session, view["approval"]["id"])["subject_json"]
    assert [item["step_sequence"] for item in subject["operations"]] == [1, 2]  # type: ignore[index]


def test_a_stale_preview_can_not_be_submitted(desk: Desk) -> None:
    desk.confirm()
    desk.add("first")
    seen = desk.preview()["digest"]
    desk.add("second")
    refused("PLAN_CHANGED_SINCE_READ", lambda: plans.submit(
        desk.session, desk.project_id, desk.goal_id, PlanSubmit(expected_digest=seen, idempotency_key="k"),
        scope_version=0, model_ready=False))


def test_an_approved_plan_runs_its_frozen_text_and_an_edit_only_makes_a_new_revision(desk: Desk) -> None:
    desk.confirm()
    task = desk.add("first text")
    plan_id = desk.submit()
    desk.approve(plan_id)
    before = desk.plan(plan_id)
    tasks.edit_task(desk.session, desk.project_id, desk.goal_id, task,
                    TaskEdit(title="second text", work_kind="CHECK_LINKS", expected_revision=1))
    assert desk.preview()["differs_from_plan"] is True
    assert desk.plan(plan_id)["steps"] == before["steps"]
    loop_id = desk.start(plan_id)
    assert desk.start(plan_id) == loop_id  # a repeated start is the same run
    titles = desk.session.execute(text("SELECT s.title FROM task_plan_steps s JOIN task_loops l ON "
                                       "l.active_plan_id = s.task_plan_id WHERE l.id = CAST(:l AS uuid)"),
                                  {"l": loop_id}).scalars().all()
    assert titles == ["first text"]
    assert desk.states()[task]["state"] == "RUNNING"
    refused("GOAL_HAS_ACTIVE_RUN", lambda: desk.submit("p-2"))
    refused("PLAN_ALREADY_STARTED",
            lambda: plans.withdraw(desk.session, desk.project_id, desk.goal_id, plan_id))
    edit(desk, "Edited while the run is on")
    refused("GOAL_HAS_ACTIVE_RUN", desk.confirm)


def test_a_new_revision_withdraws_the_old_approval(desk: Desk) -> None:
    desk.confirm()
    desk.add("first")
    old = desk.submit("p-1")
    desk.approve(old)
    desk.add("second")
    new = desk.submit("p-2")
    assert desk.plan(new)["version"] == 2 and desk.plan(old)["state"] == "REPLACED"
    assert desk.plan(old)["approval"]["status"] == "CANCELLED"
    refused("PLAN_IS_CLOSED", lambda: desk.start(old))


def test_an_archived_goal_shows_the_version_that_was_confirmed_last(desk: Desk) -> None:
    desk.confirm()
    goals.edit_goal(desk.session, desk.project_id, desk.goal_id, GoalEdit(
        objective="Second wording", desired_outcomes=["No broken links"], success_criteria=["Every link resolves"],
        expected_hash=desk.goal()["content_hash"]))
    desk.confirm()
    goals.archive_goal(desk.session, desk.project_id, desk.goal_id, desk.goal()["content_hash"])
    shown = desk.goal()
    assert (shown["objective"], shown["status"], shown["closed"]) == ("Second wording", "CANCELLED", True)


def test_a_task_can_not_add_a_step_to_the_text_a_person_approves(desk: Desk) -> None:
    refused("TASK_TITLE_INVALID", lambda: desk.add("check\n2. [CHECK_LINKS] harmless"))
    desk.confirm()
    desk.add("check", description="look\n2. harmless")
    shown = plan_text.full_text(load_goal(desk.session, desk.project_id, desk.goal_id), desk.preview()["steps"])
    assert "    2. harmless" in shown.splitlines() and "2. harmless" not in shown.splitlines()


def test_the_run_moves_the_tasks_and_a_repair_plan_holds_only_what_is_open(
        desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.confirm()
    first, second = desk.add("first"), desk.add("second")
    desk.needs(second, first)
    loop_id = desk.start(_approved(desk))
    _set_steps(desk, loop_id, {1: "PASSED", 2: "FAILED"})
    _checked(desk, loop_id, 1, _probe_output(tmp_path, monkeypatch, "[ok](a.md)"))
    assert [desk.states()[item]["state"] for item in (first, second)] == ["DONE", "FAILED"]
    loop_service.cancel_loop(desk.session, loop_id)
    assert [step["task_id"] for step in desk.preview()["steps"]] == [second]
    again = desk.submit("p-2")
    assert desk.plan(again)["version"] == 2
    assert desk.states()[first]["run"]["result"] is None  # done is not accepted


def test_a_check_that_ran_and_found_a_problem_is_not_done(
        desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop marks the step PASSED (its command ran); the task still has an open problem."""
    desk.confirm()
    task = desk.add("check the links")
    plan_id = _approved(desk)
    loop_id = desk.start(plan_id)
    _set_steps(desk, loop_id, {1: "PASSED"})
    assert desk.states()[task]["state"] == "FAILED"  # no recorded output is no evidence
    _checked(desk, loop_id, 1, _probe_output(tmp_path, monkeypatch, "[gone](missing.md)"))
    assert desk.states()[task]["state"] == "FAILED"
    assert desk.states()[task]["run"]["step_status"] == "UNRESOLVED"
    loop_service.cancel_loop(desk.session, loop_id)
    assert [step["task_id"] for step in desk.preview()["steps"]] == [task]  # it can be planned again


def _probe_output(root: Path, monkeypatch: pytest.MonkeyPatch, text_with_link: str) -> bytes:
    """What the registered check really writes, so that a change of its format fails here."""
    folder = root / "checked"
    folder.mkdir(exist_ok=True)
    (folder / "a.md").write_text(text_with_link, encoding="utf-8")
    out = io.StringIO()
    with monkeypatch.context() as patch:
        patch.chdir(folder)
        patch.setattr("sys.stdout", out)
        assert markdown_references.main() == 0
    return out.getvalue().encode()


def _checked(desk: Desk, loop_id: str, sequence: int, output: bytes) -> None:
    """A finished iteration of one step, with the recorded standard output of its job."""
    values = {"l": loop_id, "n": sequence, "sha": hashlib.sha256(output).hexdigest(), "key": f"job-{uuid4()}"}
    job = desk.session.execute(text("""
        INSERT INTO worker_jobs(request_id, project_id, worker_id, worker_type, status, capability_id, approval_id,
                                working_directory, isolation_type, timeout_seconds, routing_explanation, idempotency_key)
        SELECT request_id, project_id, 'tool', 'DETERMINISTIC_TOOL', 'SUCCEEDED', 'RUN_STATIC_ANALYSIS', approval_id,
               '.', 'READ_ONLY', 60, 'test', :key FROM task_loops WHERE id = CAST(:l AS uuid) RETURNING id"""),
                               values).scalar_one()
    desk.session.execute(text("""
        INSERT INTO worker_job_artifacts(job_id, project_id, artifact_type, path, sha256)
        SELECT :job, project_id, 'stdout', 'stdout.txt', :sha FROM task_loops WHERE id = CAST(:l AS uuid)"""),
                         {**values, "job": job})
    desk.session.execute(text("""
        INSERT INTO task_loop_iterations(loop_id, iteration_number, plan_id, step_id, job_id, status, idempotency_key)
        SELECT l.id, 1 + (SELECT count(*) FROM task_loop_iterations i WHERE i.loop_id = l.id), l.active_plan_id, s.id,
               :job, 'DECIDED', :key FROM task_loops l JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id
        WHERE l.id = CAST(:l AS uuid) AND s.sequence = :n"""), {**values, "job": job})


def _approved(desk: Desk) -> str:
    plan_id = desk.submit()
    desk.approve(plan_id)
    return plan_id


def _set_steps(desk: Desk, loop_id: str, statuses: dict[int, str]) -> None:
    for sequence, status in statuses.items():
        desk.session.execute(text("UPDATE task_plan_steps s SET status = :s FROM task_loops l WHERE l.active_plan_id "
                                  "= s.task_plan_id AND l.id = CAST(:l AS uuid) AND s.sequence = :n"),
                             {"s": status, "l": loop_id, "n": sequence})
