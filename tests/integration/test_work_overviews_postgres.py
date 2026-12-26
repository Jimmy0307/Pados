# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Monitor, decision queue, recovery and the HTTP routes of the web work loop, on PostgreSQL (rolled back)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.factory_desk.routes import register_factory_routes
from pados.loop import service as loop_service
from pados.memory import service as memory_service
from pados.work_management import factory_view, http, routes, runs
from pados.work_management.decisions import decision_queue
from pados.work_management.recovery import recovery_items
from pados.work_management.runs import list_runs
from pados.work_management.today import day_of_person, today_view
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk  # noqa: F401
from tests.work_management.test_factory_view import made


def started(desk: Desk) -> tuple[str, str]:
    desk.confirm()
    task = desk.add("Check links")
    plan_id = desk.submit()
    desk.approve(plan_id)
    return desk.start(plan_id), task


def update(desk: Desk, sql: str, **values: Any) -> None:
    desk.session.execute(text(sql), values)


def loop_status(desk: Desk, loop_id: str, status: str) -> None:
    update(desk, "UPDATE task_loops SET status = :s WHERE id = CAST(:l AS uuid)", s=status, l=loop_id)


def only_run(desk: Desk) -> dict[str, Any]:
    (run,) = list_runs(desk.session, desk.project_id)["loops"]
    return dict(run)


def recover(desk: Desk) -> list[dict[str, Any]]:
    return list(recovery_items(desk.session, None, desk.project_id)["items"])


def waiting(desk: Desk) -> list[dict[str, Any]]:
    return list(decision_queue(desk.session, None, desk.project_id)["items"])


def test_a_live_run_shows_its_step_its_goal_and_what_can_be_done(desk: Desk) -> None:
    loop_id, _ = started(desk)
    run = only_run(desk)
    assert (run["id"], run["status"], run["goal_id"], run["stale"]) == (loop_id, "RUNNING", desk.goal_id, False)
    assert run["step"]["title"] == "Check links" and (run["steps_passed"], run["steps_total"]) == (0, 1)
    assert run["elapsed_seconds"] >= 0 and run["last_activity_at"] is not None
    assert [item["id"] for item in run["actions"]] == ["step", "pause", "cancel"]
    assert recover(desk) == [] and waiting(desk) == []


def test_a_silent_run_is_stale_and_recovery_offers_to_reconcile(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    started(desk)
    monkeypatch.setattr(runs, "SILENT_SECONDS", -1)  # the loop's events are append-only, so time is not moved back
    (item,) = recover(desk)
    assert (item["severity"], item["code"], item["advice"]) == ("STALE", "RUN_IS_SILENT", "RECONCILE")
    assert item["actions"][0]["id"] == "reconcile"


def test_a_paused_run_waits_for_a_person_in_both_lists(desk: Desk) -> None:
    loop_id, _ = started(desk)
    loop_service.pause_loop(desk.session, loop_id)
    (item,) = recover(desk)
    assert (item["code"], item["advice"]) == ("PAUSED_BY_OPERATOR", "RESUME_OR_STOP")
    (decision,) = waiting(desk)
    assert (decision["kind"], decision["where"]) == ("RECOVERY", "RECOVERY")
    loop_service.cancel_loop(desk.session, loop_id)
    assert recover(desk) == [] and waiting(desk) == []


def test_a_failed_run_leaves_the_list_when_a_new_plan_replaces_it(desk: Desk) -> None:
    loop_id, _ = started(desk)
    update(desk, "UPDATE task_loops SET status = 'FAILED_TERMINAL', completed_at = now() WHERE id = CAST(:l AS uuid)",
           l=loop_id)
    (item,) = recover(desk)
    assert (item["severity"], item["advice"], item["actions"]) == ("FAILED", "NEW_PLAN", [])
    desk.submit("p-2")
    assert recover(desk) == []


def test_a_plan_waits_with_its_steps_and_an_expired_approval_is_a_recovery_item(desk: Desk) -> None:
    desk.confirm()
    desk.add("Check links", description="In the guide")
    desk.add("Call the printer", kind=None)
    plan_id = desk.submit()
    (decision,) = waiting(desk)
    assert (decision["kind"], decision["where"], decision["goal_id"]) == ("PLAN", "CONTROL_CENTER", desk.goal_id)
    assert [step["title"] for step in decision["evidence"]["steps"]] == ["Check links"]
    assert len(decision["evidence"]["left_out"]) == 1 and decision["evidence"]["routes_work"] is True
    desk.approve(plan_id)
    assert waiting(desk) == []
    update(desk, "UPDATE control_approvals SET expires_at = now() - interval '1 minute' WHERE project_id = "
                 "CAST(:p AS uuid) AND status = 'APPROVED' AND expires_at IS NOT NULL", p=desk.project_id)
    (item,) = recover(desk)
    assert (item["kind"], item["code"], item["advice"]) == ("PLAN", "APPROVAL_EXPIRED", "NEW_PLAN")


def test_factory_decisions_are_in_the_queue_with_their_terminal_command(desk: Desk, tmp_path: Path) -> None:
    made(tmp_path / "factory")
    found = [item for item in decision_queue(desk.session, tmp_path / "factory")["items"] if item["kind"] == "FACTORY"]
    assert found[0]["where"] == "TERMINAL" and found[0]["commands"][0].startswith("pados factory decide ")
    assert not any(item["kind"] == "FACTORY" for item in waiting(desk))  # it belongs to no PADOS project


def _ended_job(desk: Desk, loop_id: str, status: str, days: int) -> str:
    """A worker job outside a loop, as an ended one is stored."""
    key = str(uuid4())
    update(desk, """
        INSERT INTO worker_jobs(request_id, project_id, worker_id, worker_type, status, capability_id, approval_id,
          working_directory, isolation_type, timeout_seconds, queued_at, completed_at, routing_explanation, idempotency_key)
        SELECT request_id, project_id, 'w', 'DETERMINISTIC_TOOL', :s, 'check-links', approval_id, '.', 'READ_ONLY', 60,
          now() - make_interval(days => :d), now() - make_interval(days => :d), 'test', :k
        FROM task_loops WHERE id = CAST(:l AS uuid)""", s=status, d=days, k=key, l=loop_id)
    return str(desk.session.execute(text("SELECT id::text FROM worker_jobs WHERE idempotency_key = :k"), {"k": key}).scalar_one())


@pytest.mark.parametrize("status", ["FAILED", "TIMED_OUT"])
def test_an_ended_job_outside_a_loop_leaves_the_list_like_an_ended_run(desk: Desk, status: str) -> None:
    loop_id, _ = started(desk)
    recent, _old = _ended_job(desk, loop_id, status, 13), _ended_job(desk, loop_id, status, 15)
    assert [item["id"] for item in recover(desk) if item["kind"] == "JOB"] == [recent]


def test_a_factory_run_nobody_can_judge_is_not_called_blocked(desk: Desk, tmp_path: Path) -> None:
    made(tmp_path, decisions=[])
    made(tmp_path, "20261224-0a1b2c3d", decisions=[])
    (tmp_path / "20261224-0a1b2c3d" / "state.json").write_text("{", encoding="utf-8")
    found = [item for item in recovery_items(desk.session, tmp_path)["items"] if item["kind"] == "FACTORY"]
    assert {item["code"]: item["severity"] for item in found} == {
        "STOPPED_OR_WORKING": "UNKNOWN", "RUN_STATE_UNREADABLE": "FAILED"}


def test_a_shortened_list_of_factory_runs_is_said(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made(tmp_path, decisions=[])
    assert recovery_items(desk.session, tmp_path)["truncated"] is False
    monkeypatch.setattr(factory_view, "RUNS_MAX", 0)
    assert recovery_items(desk.session, tmp_path)["truncated"] is True


def test_a_shortened_decision_queue_is_said(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that waits for a person may be among those that were cut, so the page must not look complete."""
    loop_id, _ = started(desk)
    made(tmp_path, decisions=[])

    def cut(factory: Path | None = None, project: str | None = desk.project_id) -> bool:
        return bool(decision_queue(desk.session, factory, project)["truncated"])

    assert cut() is False and cut(tmp_path, None) is False
    with monkeypatch.context() as patch:
        patch.setattr(factory_view, "RUNS_MAX", 0)
        assert cut(tmp_path, None) is True
    monkeypatch.setattr(runs, "RUNS_MAX", 1)
    assert cut() is True
    loop_service.cancel_loop(desk.session, loop_id)
    assert cut() is False  # the running ones come first, so only ended ones were cut: nobody waits for them


def test_today_says_when_running_work_was_cut(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    started(desk)
    assert today_view(desk.session, None, day_of_person(None))["truncated"] is False
    monkeypatch.setattr(runs, "RUNS_MAX", 1)
    assert today_view(desk.session, None, day_of_person(None))["truncated"] is True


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

    routes.register_work_routes(app, SimpleNamespace(), control_auth=Depends(lambda: None), session_scope=shared)
    register_factory_routes(app, SimpleNamespace(), control_auth=Depends(lambda: None), session_scope=shared)
    return TestClient(app)


def test_the_whole_loop_over_http(desk: Desk, client: TestClient) -> None:
    root = f"/control/projects/{desk.project_id}/goals"
    created = client.post(root, json={"objective": "Tidy", "desired_outcomes": ["Tidy"], "success_criteria": ["It is tidy"],
                                      "idempotency_key": f"g-{uuid4()}"}).json()["goal"]
    goal = f"{root}/{created['id']}"

    def task(title: str, parent: str | None = None) -> str:
        body = client.post(f"{goal}/tasks", json={"title": title, "parent_id": parent, "work_kind": "CHECK_LINKS",
                                                  "idempotency_key": f"t-{uuid4()}"}).json()
        return next(str(item["id"]) for item in body["tasks"] if item["title"] == title)

    first, second = task("One"), task("Two")
    page = client.post(f"{goal}/tasks/{second}/dependencies", json={"depends_on_id": first}).json()
    assert next(item for item in page["tasks"] if item["id"] == second)["state"] == "BLOCKED"
    cycle = client.post(f"{goal}/tasks/{first}/dependencies", json={"depends_on_id": second})
    assert cycle.status_code == 409 and cycle.json()["detail"].startswith("TASK_DEPENDENCY_CYCLE")
    page = client.post(f"{goal}/confirm", json={"expected_hash": page["goal"]["content_hash"]}).json()
    made_plan = client.post(f"{goal}/plans", json={"expected_digest": page["preview"]["digest"],
                                                   "idempotency_key": "p"}).json()
    plan = made_plan["plans"][0]
    assert plan["state"] == "WAITING_APPROVAL" and len(plan["steps"]) == 2
    early = client.post(f"{goal}/plans/{plan['id']}/start")
    assert early.status_code == 409 and early.json()["detail"].startswith("PLAN_NOT_APPROVED")
    desk.goal_id = created["id"]
    desk.approve(plan["id"])
    running = client.post(f"{goal}/plans/{plan['id']}/start").json()
    assert running["plans"][0]["state"] == "RUNNING"
    assert client.get("/control/runs", params={"project_id": desk.project_id}).json()["loops"][0]["goal_id"]


@pytest.mark.parametrize("path", ["runs", "decisions", "recovery", "factory-runs"])
def test_the_overviews_answer_without_a_project(client: TestClient, path: str) -> None:
    assert client.get(f"/control/{path}").json()["status"] == "ok"


def test_the_map_has_every_open_goal_with_its_tasks(desk: Desk, client: TestClient) -> None:
    first = desk.add("One")
    child = desk.add("Part", parent=first)
    page = client.get(f"/control/projects/{desk.project_id}/goal-map").json()
    assert [(row["id"], row["parent_id"], row["state"]) for row in page["goals"][0]["tasks"]] == [
        (first, None, "READY"), (child, first, "READY")]
    assert page["closed_goals"] == 0 and page["truncated"] is False


def test_refusals_are_clean(desk: Desk, client: TestClient) -> None:
    root = f"/control/projects/{desk.project_id}/goals"
    assert client.get(f"{root}/{uuid4()}").status_code == 404
    assert client.get(f"{root}/not-an-id").status_code == 422
    assert client.get("/control/factory-runs/..%2Fx").status_code == 404
    assert client.get("/control/factory-runs/20260101-00000000").json()["detail"] == "RUN_NOT_FOUND"


@pytest.mark.parametrize("approve", [True, False])
def test_a_proposed_decision_is_answered_once_and_stays_in_the_ledger(desk: Desk, approve: bool) -> None:
    proposed = memory_service.record_decision(
        desk.session, project_id=desk.project_id, run_id=None, decision_type="architecture", question="Which store?",
        decision="PostgreSQL", rationale="one authority", status="PROPOSED")
    (item,) = waiting(desk)
    assert item["where"] == "MEMORY_PAGE" and item["memory_id"] and item["id"] == f"proposal:{proposed}"
    answer = memory_service.answer_proposed_decision(desk.session, proposed, approve=approve, rationale="agreed on Monday",
                                                     decided_by="cli")
    assert waiting(desk) == []
    kept = desk.session.execute(text("SELECT status, supersedes_decision_id::text FROM memory_decisions "
                                     "WHERE id IN (CAST(:a AS uuid), CAST(:b AS uuid)) ORDER BY supersedes_decision_id NULLS FIRST"),
                                {"a": proposed, "b": answer}).all()
    assert [tuple(row) for row in kept] == [("PROPOSED", None), ("APPROVED" if approve else "REJECTED", proposed)]
    for again in (proposed, answer):
        with pytest.raises(ValueError, match="DECISION_ALREADY_ANSWERED"):
            memory_service.answer_proposed_decision(desk.session, again, approve=True, rationale="x", decided_by="cli")
