# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 and desk fixtures are imported by name and requested as test parameters
"""One work request from ask to start without a page that remembers it, typed task inputs, and a goal a person closes.

Uses the D1 fixture (PADOS_RC2_APPROVAL_BINDING_TEST_DATABASE_URL); every test is one rolled-back transaction.
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from pados.config import get_settings
from pados.control import service as control_service
from pados.enterprise.classification import DataClassification
from pados.loop import service as loop_service
from pados.work_kinds import inputs
from pados.work_kinds.pictures import ProjectPictures
from pados.work_kinds.project_checks import RegisteredChecks, check_of
from pados.work_management import achievement, goals, outputs, plans, recovery, request_runs, run_close, runs, tasks
from pados.work_management.achievement import GoalAchieve
from pados.work_management.common import WorkRefused, load_goal
from pados.work_management.goals import GoalCreate
from pados.work_management.plans import PlanSubmit
from pados.work_management.request_runs import WorkAsk
from pados.work_management.tasks import TaskCreate
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, _set_steps, desk, refused  # noqa: F401
from pados.worker.service import record_job_event
from tests.pictures.picture_samples import png
from tests.work_kinds.test_picture_inputs import Levels as NoLevels
from tests.work_kinds.test_work_kinds import Reader

DOCUMENT = {"documents": [{"document_id": "a", "version": 2}]}


@dataclass
class Asker:
    desk: Desk

    @property
    def session(self) -> Any:
        return self.desk.session

    def binder(self) -> Any:
        return request_runs.binder(self.desk.project_id, level=lambda: DataClassification.INTERNAL, reader=Reader())

    def ask(self, kind: str = "CHECK_LINKS", given: dict[str, Any] | None = None, *, key: str = "r-1",
            ready: bool = False, title: str = "Check the guide") -> dict[str, Any]:
        return request_runs.ask(self.session, self.desk.project_id, WorkAsk(
            title=title, text="In docs", work_kind=kind, inputs=given or {}, idempotency_key=key),
            scope_version=0, model_ready=ready, bind=self.binder())

    def decide(self, run: dict[str, Any], status: str = "APPROVED") -> None:
        control_service.decide_approval(self.session, run["approval"]["id"], version=run["approval"]["version"],
                                        status=status, reason="", idempotency_key=f"d-{uuid4()}")

    def start(self, run: dict[str, Any]) -> dict[str, Any]:
        return request_runs.start(self.session, run["id"], settings=SimpleNamespace())

    def view(self, run: dict[str, Any]) -> dict[str, Any]:
        return request_runs.view(self.session, run["id"])

    def expire(self, run: dict[str, Any]) -> None:
        self.session.execute(text("UPDATE control_approvals SET expires_at = now() - interval '1 minute' "
                                  "WHERE id = CAST(:i AS uuid)"), {"i": run["approval"]["id"]})

    def recovery(self) -> list[tuple[str, str, str]]:
        return [(item["kind"], item["code"], item["advice"])
                for item in recovery.recovery_items(self.session, None, self.desk.project_id)["items"]]


@pytest.fixture
def asker(desk: Desk) -> Asker:
    return Asker(desk)


# --- one request ------------------------------------------------------------------------------------------------------
def test_a_request_is_started_from_its_id_alone_and_only_once(asker: Asker) -> None:
    run = asker.ask()
    assert run["state"] == "WAITING_APPROVAL" and run["step"]["work_kind"] == "CHECK_LINKS"
    refused("PLAN_NOT_APPROVED", lambda: asker.start(run))
    asker.decide(run)
    assert asker.view(run)["state"] == "APPROVED"
    assert asker.recovery() == [("REQUEST", "APPROVED_NOT_STARTED", "START_REQUEST")]
    first, again = asker.start(run), asker.start(run)
    assert (first["state"], first["loop_status"]) == ("STARTED", "RUNNING") and again["loop_id"] == first["loop_id"]
    assert asker.recovery() == []


def test_an_old_request_that_was_approved_today_is_not_forgotten(asker: Asker) -> None:
    run = asker.ask()
    asker.decide(run)
    asker.session.execute(text("UPDATE control_approvals SET created_at = now() - interval '20 days' "
                               "WHERE id = CAST(:i AS uuid)"), {"i": run["approval"]["id"]})
    assert asker.recovery() == [("REQUEST", "APPROVED_NOT_STARTED", "START_REQUEST")]
    asker.session.execute(text("UPDATE control_approvals SET decided_at = now() - interval '20 days' "
                               "WHERE id = CAST(:i AS uuid)"), {"i": run["approval"]["id"]})
    assert asker.recovery() == []


def test_a_list_of_approved_requests_that_is_cut_says_so(asker: Asker, monkeypatch: pytest.MonkeyPatch) -> None:
    asker.decide(asker.ask())
    assert recovery.recovery_items(asker.session, None, asker.desk.project_id)["truncated"] is False
    monkeypatch.setattr(recovery, "_LISTED", 1)
    assert recovery.recovery_items(asker.session, None, asker.desk.project_id)["truncated"] is True


def test_asking_twice_with_one_key_is_one_request_with_one_approval(asker: Asker) -> None:
    first, again = asker.ask(), asker.ask()
    assert (first["id"], first["approval"]["id"]) == (again["id"], again["approval"]["id"])
    with pytest.raises(ValueError, match="CONFLICT"):
        asker.ask("DOCUMENT_TO_MARKDOWN", DOCUMENT)


def test_a_second_run_of_a_project_waits_for_the_first_with_a_code(asker: Asker) -> None:
    first, second = asker.ask(), asker.ask(key="r-2", title="Another")
    asker.decide(first)
    asker.decide(second)
    asker.start(first)
    with pytest.raises(WorkRefused) as raised:
        asker.start(second)
    assert (raised.value.code, raised.value.detail) == ("PROJECT_HAS_ACTIVE_RUN", asker.view(first)["loop_id"])
    assert asker.view(second)["state"] == "APPROVED" and asker.start(first)["state"] == "STARTED"


@pytest.mark.parametrize("how", ["expired", "refused"])
def test_an_approval_that_is_gone_is_asked_for_again_and_never_given(asker: Asker, how: str) -> None:
    run = asker.ask()
    asker.decide(run, "APPROVED" if how == "expired" else "REJECTED")
    if how == "expired":
        asker.expire(run)
        assert asker.recovery() == [("REQUEST", "APPROVAL_EXPIRED", "ASK_AGAIN")]
        refused("APPROVAL_EXPIRED", lambda: asker.start(run))
    else:
        refused("PLAN_NOT_APPROVED", lambda: asker.start(run))
    again = request_runs.propose(asker.session, run["id"])
    assert again["state"] == "WAITING_APPROVAL" and again["approval"]["id"] != run["approval"]["id"]
    assert request_runs.propose(asker.session, run["id"])["approval"]["id"] == again["approval"]["id"]
    asker.decide(again)
    assert asker.start(run)["state"] == "STARTED"


def test_the_approval_names_the_documents_and_the_loop_runs_the_kind(asker: Asker) -> None:
    run = asker.ask("DOCUMENT_TO_MARKDOWN", DOCUMENT)
    assert "Plan" in run["approval"]["proposal_summary"] and "sha256" in run["approval"]["proposal_summary"]
    asker.decide(run)
    loop = asker.start(run)["loop_id"]
    step = asker.session.execute(text(
        "SELECT s.command_id, s.failure_policy, s.output_contract FROM task_loops l "
        "JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id WHERE l.id = CAST(:l AS uuid)"),
        {"l": loop}).mappings().one()
    assert (step["command_id"], step["failure_policy"]) == ("kind_document_to_markdown", "retry_transient")
    assert step["output_contract"] == {"pados_capability_outcome": "pados.capability-outcome.v1"}


def test_a_summary_binds_document_versions_and_needs_the_model(asker: Asker) -> None:
    refused("LOCAL_MODEL_NOT_READY", lambda: asker.ask("SUMMARIZE", DOCUMENT))
    run = asker.ask("SUMMARIZE", DOCUMENT, ready=True)
    assert "reads only the beginning of: Plan" in run["approval"]["proposal_summary"]
    body = asker.session.execute(text("SELECT body FROM control_work_requests WHERE id = CAST(:i AS uuid)"),
                                 {"i": run["id"]}).scalar_one()
    frozen = inputs.frozen_step(body, 1)
    assert frozen is not None and frozen["values"]["documents"][0]["sha256"] == "a" * 64
    assert "x" * 100 not in body  # references, never the text


def test_a_request_from_before_kinds_existed_can_be_started(asker: Asker) -> None:
    run = asker.ask()
    stored = asker.session.execute(text("SELECT body FROM control_work_requests WHERE id = CAST(:i AS uuid)"),
                                   {"i": run["id"]}).scalar_one()
    assert "work" not in json.loads(stored) or json.loads(stored)["work"]["steps"]
    assert run["step"]["command_id"] == "markdown_reference_check"


def test_a_request_of_a_goal_plan_stays_with_its_goal(asker: Asker) -> None:
    desk = asker.desk
    desk.confirm()
    desk.add("Check links")
    plan = desk.plan(desk.submit())
    found = request_runs.view(asker.session, plan["request_id"])
    assert found["state"] == "NOT_RUNNABLE"
    refused("WORK_REQUEST_BELONGS_TO_A_GOAL", lambda: request_runs.start(asker.session, plan["request_id"],
                                                                         settings=SimpleNamespace()))


def test_an_unknown_request_is_not_found(asker: Asker) -> None:
    refused("WORK_REQUEST_NOT_FOUND", lambda: request_runs.view(asker.session, str(uuid4())))


# --- typed task inputs ------------------------------------------------------------------------------------------------
def test_a_task_keeps_its_inputs_and_the_plan_freezes_them(asker: Asker) -> None:
    desk = asker.desk
    # A caller without project knowledge can not name documents.
    refused("KNOWLEDGE_NOT_CONFIGURED", lambda: desk.add("Documents", kind="DOCUMENT_TO_MARKDOWN", work_inputs=DOCUMENT))
    row = tasks.create_task(desk.session, desk.project_id, desk.goal_id, tasks.TaskCreate(
        title="Documents", work_kind="DOCUMENT_TO_MARKDOWN", work_inputs=DOCUMENT, idempotency_key="k"),
        asker.binder())
    assert desk.row(row["id"])["work_inputs"]["documents"][0]["text_sha256"] == "b" * 64
    desk.confirm()
    plan_id = desk.submit()
    desk.approve(plan_id)
    loop = desk.start(plan_id)
    body = desk.session.execute(text("SELECT r.body FROM control_work_requests r JOIN task_loops l ON l.request_id = r.id "
                                     "WHERE l.id = CAST(:l AS uuid)"), {"l": loop}).scalar_one()
    frozen = inputs.frozen_step(body, 1)
    assert frozen is not None and frozen["kind"] == "DOCUMENT_TO_MARKDOWN" and "= " in json.loads(body)["request_text"]


def test_unknown_kinds_and_inputs_without_a_kind_are_refused(desk: Desk) -> None:
    refused("WORK_KIND_NOT_AVAILABLE", lambda: desk.add("x", kind="SEND_MAIL"))
    refused("WORK_INPUT_INVALID", lambda: desk.add("x", kind=None, work_inputs={"a": 1}))


# --- a goal a person closes -------------------------------------------------------------------------------------------
def achieve(desk: Desk, outcome: Any = "ACHIEVED", seen: bool = False, note: str = "") -> str:
    done = achievement.achieve_goal(desk.session, desk.project_id, desk.goal_id, GoalAchieve(
        expected_hash=desk.goal()["content_hash"], outcome=outcome, note=note, open_work_seen=seen))
    return str(done.current["status"])


def test_only_a_person_closes_a_goal_and_open_work_must_be_seen(desk: Desk) -> None:
    refused("GOAL_NOT_CONFIRMED", lambda: achieve(desk))
    desk.confirm()
    desk.add("Check links")
    plan_id = desk.submit()
    desk.approve(plan_id)
    loop = desk.start(plan_id)
    refused("GOAL_HAS_ACTIVE_RUN", lambda: achieve(desk, seen=True))
    _set_steps(desk, loop, {1: "PASSED"})
    desk.session.execute(text("UPDATE task_loops SET status = 'COMPLETED', completed_at = now() "
                              "WHERE id = CAST(:l AS uuid)"), {"l": loop})
    assert desk.goal()["status"] == "ACTIVE"  # finished work alone never closes it
    desk.add("Read it again", kind=None)
    refused("GOAL_HAS_OPEN_WORK", lambda: achieve(desk))
    assert achieve(desk, "PARTIALLY_ACHIEVED", seen=True, note="Good enough") == "PARTIALLY_ACHIEVED"
    assert desk.plan(plan_id)["status"] == "COMPLETED" and desk.goal()["closed"]
    (event,) = [row for row in goals.goal_history(desk.session, load_goal(desk.session, desk.project_id, desk.goal_id))
                if row["event_type"] == "PROJECT_GOAL_PARTIALLY_ACHIEVED"]
    assert event["payload"]["progress"]["tasks_done"] == 1 and event["payload"]["progress"]["tasks"] == 2
    refused("GOAL_IS_CLOSED", lambda: desk.add("late"))
    assert achieve(desk, "PARTIALLY_ACHIEVED") == "PARTIALLY_ACHIEVED"
    refused("GOAL_IS_CLOSED", lambda: achieve(desk))


def test_a_goal_is_closed_while_another_one_holds_the_active_place(desk: Desk) -> None:
    desk.confirm()
    desk.add("Check links")
    plan_id = desk.submit()
    desk.approve(plan_id)
    desk.start(plan_id)
    first = desk.goal_id
    desk.goal_id = goals.create_goal(desk.session, desk.project_id, GoalCreate(
        objective="Second", desired_outcomes=["a"], success_criteria=["b"], idempotency_key="g-2")).root_id
    desk.confirm()
    assert achieve(desk) == "ACHIEVED"
    desk.goal_id = first
    assert desk.goal()["status"] == "ACTIVE"


# --- what an approval covers, and one run to its files -------------------------------------------------------------
def _subject(asker: Asker, run: dict[str, Any]) -> dict[str, Any]:
    return dict(asker.session.execute(text("SELECT subject_json FROM control_approvals WHERE id = CAST(:i AS uuid)"),
                                      {"i": run["approval"]["id"]}).scalar_one())


def _steps(asker: Asker, loop_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in asker.session.execute(text(
        "SELECT s.* FROM task_loops l JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id "
        "WHERE l.id = CAST(:l AS uuid)"), {"l": loop_id}).mappings()]


def test_the_link_check_is_exactly_one_read_only_step_bound_to_the_root_goal(asker: Asker) -> None:
    run = asker.ask()
    subject = _subject(asker, run)
    assert (subject["kind"], subject["request_id"]) == ("WORK_ROUTE", run["id"])
    assert subject["actor"] == {"surfaces": ["TASK_LOOP"], "worker_types": ["DETERMINISTIC_TOOL"]}
    assert subject["operations"] == [{"step_sequence": 1, "capability_id": "RUN_STATIC_ANALYSIS",
                                      "command_id": "markdown_reference_check", "max_risk_level": "LOW"}]
    asker.decide(run)
    (step,) = _steps(asker, asker.start(run)["loop_id"])
    assert (step["command_id"], step["required_capability"]) == ("markdown_reference_check", "RUN_STATIC_ANALYSIS")
    assert step["output_contract"] == {"pados_capability_outcome": "pados.capability-outcome.v1"}


def test_the_summary_goes_to_the_local_model_only_with_no_command(asker: Asker) -> None:
    run = asker.ask("SUMMARIZE", ready=True)
    subject = _subject(asker, run)
    assert subject["actor"] == {"surfaces": ["TASK_LOOP"], "worker_types": ["OLLAMA"]}
    assert subject["operations"] == [{"step_sequence": 1, "capability_id": "SUMMARIZE", "command_id": None,
                                      "max_risk_level": "LOW"}]
    asker.decide(run)
    (step,) = _steps(asker, asker.start(run)["loop_id"])
    assert step["command_id"] is None and not step["output_contract"]  # a model never declares the goal met


def test_an_approved_kind_makes_checked_files(asker: Asker, tmp_path: Path) -> None:
    (tmp_path / "project").mkdir()
    asker.session.execute(text("UPDATE projects SET root_path = :r WHERE id = CAST(:p AS uuid)"),
                          {"r": str(tmp_path / "project"), "p": asker.desk.project_id})
    facts = [{"section": f"D{number}", "fact": f"Fact {number}", "kind": "OBSERVATION"} for number in range(1, 9)]
    run = asker.ask("EIGHT_D_REPORT", {"facts": facts, "language": "en"}, title="Scratches")
    asker.decide(run)
    loop_id = asker.start(run)["loop_id"]

    @contextmanager
    def same(_settings: Any) -> Iterator[Any]:
        yield asker.session

    done = loop_service.run_step(get_settings(), loop_id=loop_id, artifact_root=tmp_path / "artifacts",
                                 idempotency_key="step-1", session_factory=same)
    assert done["loop"]["status"] == "COMPLETED", done
    job_id = str(asker.session.execute(text("SELECT job_id FROM task_loop_iterations WHERE loop_id = CAST(:l AS uuid)"),
                                       {"l": loop_id}).scalar_one())
    assert [item["name"] for item in outputs.list_outputs(asker.session, job_id)] == ["8d-report.json", "8d-report.md"]
    report = outputs.read_output(asker.session, tmp_path / "artifacts", job_id, "8d-report.md")
    assert b"Fact 8" in report.data
    refused("OUTPUT_NOT_FOUND", lambda: outputs.read_output(asker.session, tmp_path / "artifacts", job_id, "../x"))
    (path,) = asker.session.execute(text("SELECT path FROM worker_job_artifacts WHERE job_id = CAST(:j AS uuid) AND "
                                         "artifact_type = 'output:8d-report.md'"), {"j": job_id}).scalars()
    Path(path).write_text("changed", encoding="utf-8")
    refused("ARTIFACT_INTEGRITY_MISMATCH",
            lambda: outputs.read_output(asker.session, tmp_path / "artifacts", job_id, "8d-report.md"))
    copies = tmp_path / "artifacts" / "worker_jobs" / job_id / "pictures"  # whichever way a job ends, its copies go
    for ended in ("JOB_SUCCEEDED", "JOB_FAILED", "JOB_BLOCKED", "JOB_TIMED_OUT", "JOB_CANCELLED"):
        copies.mkdir()
        (copies / "1.png").write_bytes(png())
        record_job_event(asker.session, job_id, asker.desk.project_id, "JOB_QUEUED", {})
        assert copies.is_dir()  # it will run again and needs them
        record_job_event(asker.session, job_id, asker.desk.project_id, ended, {})
        assert not copies.exists() and (copies.parent / "inputs.json").is_file()


def test_pictures_are_asked_for_approved_and_drafted_like_a_summary(asker: Asker, tmp_path: Path) -> None:
    (tmp_path / "sign.png").write_bytes(png())
    binder = request_runs.binder(asker.desk.project_id, level=lambda: DataClassification.INTERNAL, reader=Reader(),
                                 pictures=lambda: ProjectPictures(get_settings(), asker.desk.project_id, tmp_path, NoLevels()))
    asker.binder = lambda: binder  # type: ignore[method-assign]
    given = {"pictures": [{"path": "sign.png"}]}
    refused("NO_LOCAL_MODEL_SEES_PICTURES", lambda: asker.ask("DESCRIBE_PICTURE", given))
    run = asker.ask("DESCRIBE_PICTURE", given, ready=True)
    assert "sign.png (" in run["approval"]["proposal_summary"] and run["step"]["draft"] is True
    asker.decide(run)
    loop = asker.start(run)["loop_id"]
    step = asker.session.execute(text(
        "SELECT s.command_id, s.required_capability, s.step_type FROM task_loops l "
        "JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id WHERE l.id = CAST(:l AS uuid)"),
        {"l": loop}).mappings().one()
    assert dict(step) == {"command_id": None, "required_capability": "SUMMARIZE", "step_type": "DRAFT"}


def _stepped(asker: Asker, tmp_path: Path, facts: list[dict[str, str]]) -> str:
    (tmp_path / "project").mkdir()
    asker.session.execute(text("UPDATE projects SET root_path = :r WHERE id = CAST(:p AS uuid)"),
                          {"r": str(tmp_path / "project"), "p": asker.desk.project_id})
    run = asker.ask("EIGHT_D_REPORT", {"facts": facts, "language": "en"}, title="Scratches")
    asker.decide(run)
    loop_id = str(asker.start(run)["loop_id"])

    @contextmanager
    def same(_settings: Any) -> Iterator[Any]:
        yield asker.session

    for number in range(1, 9):  # what is left of an incomplete result is tried again until a limit of the loop
        if loop_service.get_loop(asker.session, loop_id)["status"] == "RUNNING":
            loop_service.run_step(get_settings(), loop_id=loop_id, artifact_root=tmp_path / "artifacts",
                                  idempotency_key=f"step-{number}", session_factory=same)
    return loop_id


def _offered(asker: Asker, loop_id: str) -> list[str]:
    [run] = [item for item in runs.list_runs(asker.session, asker.desk.project_id)["loops"] if item["id"] == loop_id]
    return [action["id"] for action in run["actions"]]


def test_a_person_closes_a_run_with_a_remark_and_keeps_its_files(asker: Asker, tmp_path: Path) -> None:
    loop_id = _stepped(asker, tmp_path, [{"section": "D2", "fact": "Scratches", "kind": "OBSERVATION"}])
    assert loop_service.get_loop(asker.session, loop_id)["status"] == "WAITING_HUMAN"
    second = asker.ask(key="r-2", title="Another")
    asker.decide(second)
    refused("PROJECT_HAS_ACTIVE_RUN", lambda: asker.start(second))
    assert "close" in _offered(asker, loop_id)
    closed = run_close.close_seen(asker.session, loop_id)
    assert closed["status"] == "CANCELLED"  # never a success: nothing can be submitted for acceptance
    assert run_close.close_seen(asker.session, loop_id)["status"] == "CANCELLED"  # pressed twice: the same answer
    events = [row["event_type"] for row in loop_service.loop_events(asker.session, loop_id)]
    assert events[-2:] == ["RUN_CLOSED_FILES_KEPT", "LOOP_CANCELLED"] and events.count("RUN_CLOSED_FILES_KEPT") == 1
    job_id = str(loop_service.loop_iterations(asker.session, loop_id)[-1]["job_id"])
    names = [item["name"] for item in outputs.list_outputs(asker.session, job_id)]
    assert names and outputs.read_output(asker.session, tmp_path / "artifacts", job_id, names[0]).data
    assert asker.start(second)["state"] == "STARTED" and _offered(asker, loop_id) == []


def test_only_a_waiting_run_with_files_can_be_closed_this_way(asker: Asker) -> None:
    run = asker.ask()
    asker.decide(run)
    loop_id = str(asker.start(run)["loop_id"])
    refused("RUN_IS_NOT_WAITING", lambda: run_close.close_seen(asker.session, loop_id))
    asker.session.execute(text("UPDATE task_loops SET status = 'WAITING_HUMAN' WHERE id = CAST(:l AS uuid)"), {"l": loop_id})
    refused("RUN_HAS_NO_FILES", lambda: run_close.close_seen(asker.session, loop_id))
    assert "close" not in _offered(asker, loop_id)
    loop_service.cancel_loop(asker.session, loop_id)
    refused("RUN_IS_NOT_WAITING", lambda: run_close.close_seen(asker.session, loop_id))
    refused("RUN_IS_UNKNOWN", lambda: run_close.close_seen(asker.session, str(uuid4())))


# --- the commit of a project check ------------------------------------------------------------------------------------
@dataclass
class Checked:
    """A project with a Git repository and one registered check. Nothing runs here."""

    asker: Asker
    root: Path
    checks: RegisteredChecks

    def git(self, *arguments: str) -> str:
        done = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *arguments], cwd=self.root,
                              capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, name: str) -> str:
        (self.root / name).write_text("x\n", encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", name)
        return self.git("rev-parse", "HEAD")

    def binder(self) -> Any:
        return request_runs.binder(self.asker.desk.project_id, level=lambda: DataClassification.INTERNAL, reader=Reader(), checks=self.checks)


@pytest.fixture
def checked(asker: Asker, tmp_path: Path) -> Checked:
    root = tmp_path / "checked"
    root.mkdir()
    asker.session.execute(text("UPDATE projects SET root_path = :root WHERE id = CAST(:id AS uuid)"),
                          {"root": str(root), "id": asker.desk.project_id})
    made = Checked(asker, root, RegisteredChecks(tmp_path / "checks.json", tmp_path / "area"))
    made.checks.store.put(asker.desk.project_id, check_of(name="tests", argv=("{python}", "-m", "pytest"), python=str(Path(sys.executable).resolve())))
    made.git("init", "--quiet")
    return made


def test_the_approval_of_a_check_names_the_commit_and_an_old_commit_is_not_asked_for_again(checked: Checked) -> None:
    asker, now = checked.asker, checked.commit("one")
    payload = WorkAsk(title="Tests", work_kind="PROJECT_CHECK", inputs={"check": "tests", "language": "en"}, idempotency_key="c-1")
    run = request_runs.ask(asker.session, asker.desk.project_id, payload, scope_version=0, model_ready=False, bind=checked.binder())
    assert now in run["approval"]["proposal_summary"] and any(now in line for line in run["step"]["input_lines"])
    body = str(control_service.get_work_request(asker.session, run["id"])["body"])
    step = inputs.frozen_step(body, 1)
    assert step is not None and step["values"][inputs.REGISTERED]["check"]["commit"] == now
    checked.commit("two")
    asker.expire(run)
    refused("PROJECT_CHECK_CHANGED", lambda: request_runs.propose(asker.session, run["id"]))


def test_a_plan_with_a_check_is_bound_to_the_commit_it_was_read_with(checked: Checked) -> None:
    desk = checked.asker.desk
    tasks.create_task(desk.session, desk.project_id, desk.goal_id, TaskCreate(
        title="Tests", work_kind="PROJECT_CHECK", work_inputs={"check": "tests", "language": "en"}, idempotency_key="t-1"), checked.binder())
    desk.confirm()
    without = desk.preview()
    assert not without["can_submit"] and without["refusal"] and without["steps"]  # a repository without a commit
    first = checked.commit("one")
    read = desk.preview()
    assert read["can_submit"] and first in read["text"]
    second = checked.commit("two")
    refused("PLAN_CHANGED_SINCE_READ", lambda: plans.submit(desk.session, desk.project_id, desk.goal_id, PlanSubmit(
        expected_digest=read["digest"], idempotency_key="p-0"), scope_version=0, model_ready=False))
    view = desk.plan(desk.submit())
    assert second in view["text"] and first not in view["text"]
    assert second in str(control_service.get_approval(desk.session, view["approval"]["id"])["proposal_summary"])
    checked.commit("three")
    assert desk.preview()["differs_from_plan"] is True
