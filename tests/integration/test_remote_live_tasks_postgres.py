# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the live fixture is imported by name and requested as a test parameter
"""The Remote console over real PostgreSQL: what became of a sent task (A-45, A-46) and stopping a run (A-47).

Needs the two lanes of tests/integration/test_final_convergence_product_loop_postgres.py, whose harness it uses.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.loop import service as loop_service
from pados.memory.service import bootstrap_project
from pados.remote.auth import RemoteActorRegistry
from pados.remote.jobs import RemoteJobController
from pados.remote.loop_control import LoopControlBackend
from pados.remote.routes import ACTOR_HEADER, PROOF_HEADER
from pados.work_management import request_runs
from pados.work_management.request_runs import WorkAsk
from tests.integration.test_final_convergence_product_loop_postgres import (
    OPERATIONAL,
    Live,
    _decide,
    _run_task,
    _step_up,
    _submit,
    live,  # noqa: F401
)

pytestmark = pytest.mark.skipif(not OPERATIONAL, reason="DATABASE_INTEGRATION_SUITE: set PADOS_TEST_OPERATIONAL_DATABASE")


@pytest.fixture
def phone(live: Live) -> Live:
    """The owner may stop runs, the watcher may only look, the stranger belongs to another project."""
    (live.tmp / "other").mkdir()
    with Session(live.op_engine) as session, session.begin():
        other = bootstrap_project(session, name=f"other-{uuid4()}", root_path=live.tmp / "other", classification="internal")
    values = {"watcher": uuid4().hex, "stranger": uuid4().hex}
    rows = [{"actor_id": "owner", "credential_hash": hashlib.sha256(live.headers[PROOF_HEADER].encode()).hexdigest(),
             "projects": [live.project_id], "may_approve": True, "may_control_jobs": True,
             "presence_credentials": [live.authenticator.descriptor("owner-phone")]},
            {"actor_id": "watcher", "credential_hash": hashlib.sha256(values["watcher"].encode()).hexdigest(),
             "projects": [live.project_id]},
            {"actor_id": "stranger", "credential_hash": hashlib.sha256(values["stranger"].encode()).hexdigest(),
             "projects": [other], "may_control_jobs": True}]
    live.service.registry = RemoteActorRegistry.from_mapping({"actors": rows})
    live.service.jobs = RemoteJobController(LoopControlBackend(live.op_engine, live.ports.run_summary))
    live.others = {name: {ACTOR_HEADER: name, PROOF_HEADER: value} for name, value in values.items()}  # type: ignore[attr-defined]
    live.other_project = other  # type: ignore[attr-defined]
    return live


def _get(phone: Live, path: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    answer = phone.client.get(f"/remote/v1/{path}", headers=headers or phone.headers)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def _control(phone: Live, run_id: str, action: str, *, headers: dict[str, str] | None = None, project: str = "",
             intent: str = "") -> Any:
    return phone.client.post(f"/remote/v1/jobs/{run_id}/{action}", headers=headers or phone.headers, json={
        "intent_id": intent or f"c-{uuid4().hex}", "project_id": project or phone.project_id})


def _loop(phone: Live, status: str = "RUNNING") -> str:
    """A started loop of the same project; the status is set where a test needs a stop that a run would have to earn."""
    with Session(phone.op_engine) as session, session.begin():
        session.execute(text("UPDATE task_loops SET status = 'CANCELLED', completed_at = now() WHERE project_id = "
                             "CAST(:p AS uuid) AND status NOT IN ('COMPLETED','CANCELLED')"), {"p": phone.project_id})
        run = request_runs.ask(session, phone.project_id, WorkAsk(
            title="Check the guide", work_kind="CHECK_LINKS", idempotency_key=uuid4().hex), scope_version=0,
            model_ready=False, bind=None)
        _approve(session, run)
        loop_id = str(request_runs.start(session, run["id"], settings=phone.settings)["loop_id"])
        session.execute(text("UPDATE task_loops SET status = :s WHERE id = CAST(:l AS uuid)"), {"s": status, "l": loop_id})
    return loop_id


def _approve(session: Session, run: dict[str, Any]) -> None:
    control_service.decide_approval(session, run["approval"]["id"], version=run["approval"]["version"], status="APPROVED",
                                    reason="", idempotency_key=uuid4().hex)


def _status(phone: Live, loop_id: str) -> str:
    with Session(phone.op_engine) as session:
        return str(loop_service.get_loop(session, loop_id)["status"])


# --- A-46, A-45: the task from the phone ------------------------------------------------------------------------------
def _send(phone: Live, message: str = "Please check the guide") -> dict[str, Any]:
    body = {"intent_id": f"t-{uuid4().hex}", "project_id": phone.project_id, "intent_type": "START_TASK",
            "human_message": message, "priority": "HIGH"}
    answer = phone.client.post("/remote/v1/intents", headers=phone.headers, json=body)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def _task(phone: Live, request_id: str) -> dict[str, Any]:
    return next(row for row in _get(phone, "work-map")["tasks"] if row["request_id"] == request_id)


@pytest.fixture
def no_context(phone: Live, monkeypatch: pytest.MonkeyPatch) -> Live:
    """The context source of the harness is empty; sending needs one with a ScopeVersion."""
    sources = ("active_goal", "open_blockers", "pending_decisions", "recent_accepted_results", "promoted_memory", "evidence")
    found: dict[str, Any] = {name: {("item" if name == "active_goal" else "items"): "x" if name == "active_goal" else [],
                                    "provenance": {"source": "test", "project_id": phone.project_id}} for name in sources}
    reconstructor = phone.service.reconstructor
    monkeypatch.setattr(reconstructor, "_semantic", lambda _p: {**found, "scope_version": 0})
    monkeypatch.setattr(reconstructor, "_workspace", lambda _p: phone.tmp / "workspace")
    return phone


def test_a_sent_task_is_followed_from_draft_to_its_run(no_context: Live) -> None:
    phone = no_context
    sent = _send(phone)["run_id"]
    task = _task(phone, sent)
    assert (task["stage"], task["work_kind"], task["run_id"], task["assignments"], task["receipts"]) == (
        "DRAFT", None, None, [], [])
    with Session(phone.op_engine) as session, session.begin():
        run = request_runs.ask(session, phone.project_id, WorkAsk(
            title="Check the guide", work_kind="CHECK_LINKS", idempotency_key="k", draft_id=sent), scope_version=0,
            model_ready=False, bind=None)
    task = _task(phone, sent)
    assert task["stage"] == "WAITING_APPROVAL" and task["work_kind"]["id"] == "CHECK_LINKS"
    assert task["original_intent"] == "Please check the guide"
    with Session(phone.op_engine) as session, session.begin():
        _approve(session, run)
    assert _task(phone, sent)["stage"] == "APPROVED"
    with Session(phone.op_engine) as session, session.begin():
        loop = str(request_runs.start(session, run["id"], settings=phone.settings)["loop_id"])
    task = _task(phone, sent)
    assert (task["stage"], task["run_id"]) == ("RUNNING", f"loop:{loop}")


def test_the_jobs_receipts_and_acceptance_are_the_stored_ones(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = no_context
    sent = _send(phone)["run_id"]
    done = _run_task(phone, monkeypatch)
    with Session(phone.op_engine) as session, session.begin():  # the finished request takes the place of the completed draft
        session.execute(text("UPDATE control_work_requests SET idempotency_key = :k WHERE id = CAST(:i AS uuid)"),
                        {"k": f"remote-draft:{sent}:x", "i": done["request_id"]})
        jobs = session.execute(text("SELECT j.id::text FROM worker_jobs j JOIN task_loop_iterations i ON i.job_id = j.id "
                                    "WHERE i.loop_id = CAST(:l AS uuid) ORDER BY i.iteration_number"),
                               {"l": done["loop_id"]}).scalars().all()
        session.execute(text("INSERT INTO worker_job_artifacts (id, job_id, project_id, artifact_type, path, sha256) VALUES "
                             "(gen_random_uuid(), CAST(:j AS uuid), CAST(:p AS uuid), 'output:report.md', :path, :sha)"),
                        {"j": jobs[0], "p": phone.project_id, "path": str(phone.tmp / "private" / "report.md"),
                         "sha": "ab" * 32})
    task = _task(phone, sent)
    assert task["stage"] == "COMPLETED" and [row["job_id"] for row in task["assignments"]] == list(jobs)
    assert {(row["worker_type"], row["capability"], row["status"]) for row in task["assignments"]} == {
        ("DETERMINISTIC_TOOL", "READ_REPOSITORY", "SUCCEEDED")}
    assert task["artifacts"] == [{"name": "report.md", "sha256": "ab" * 32}] and len(task["receipts"]) == 3
    assert "private" not in json.dumps(task) and str(Path(phone.tmp)) not in json.dumps(_get(phone, "work-map"))
    candidate = _submit(phone, done["loop_id"])["candidate_id"]
    task = _task(phone, sent)
    assert (task["stage"], task["run_id"]) == ("RESULT_WAITING", candidate)
    waiting = _get(phone, "attention")["waiting_approval"]
    assert [row["goal"] for row in waiting if row["run_id"] == candidate] == ["Final convergence task"]
    ref = next(row["approval_ref"] for row in waiting if row["run_id"] == candidate)
    headers, proof = _step_up(phone, ref)
    assert _decide(phone, headers, ref, candidate, proof).json()["outcome"] == "COMMITTED"
    task = _task(phone, sent)
    assert task["stage"] == "RESULT_ACCEPTED" and len(task["receipts"]) == 4


def test_words_and_file_names_of_a_confidential_project_stay_home(phone: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    loop_id = _loop(phone)
    assert next(row for row in _get(phone, "attention")["running"])["goal"].startswith("Check the guide")
    with Session(phone.op_engine) as session, session.begin():
        session.execute(text("UPDATE projects SET classification = 'confidential' WHERE id = CAST(:p AS uuid)"),
                        {"p": phone.project_id})
    row = next(row for row in _get(phone, "attention")["running"] if row["run_id"] == f"loop:{loop_id}")
    assert row["goal"] is None and "Check the guide" not in json.dumps(_get(phone, "work-map"))


def test_another_project_sees_nothing_of_it(no_context: Live) -> None:
    phone = no_context
    sent, loop_id = _send(phone)["run_id"], _loop(phone)
    stranger = phone.others["stranger"]  # type: ignore[attr-defined]
    everything = json.dumps([_get(phone, name, stranger) for name in ("work-map", "attention", "jobs", "notifications")])
    assert sent not in everything and loop_id not in everything and phone.project_id not in everything
    assert phone.client.get(f"/remote/v1/jobs/loop:{loop_id}", headers=stranger).status_code == 404


# --- A-47: pause and cancel -------------------------------------------------------------------------------------------
def _controls(phone: Live, loop_id: str, headers: dict[str, str] | None = None) -> list[str]:
    return next(row["controls"] for row in _get(phone, "jobs", headers)["jobs"] if row["run_id"] == f"loop:{loop_id}")


def test_pause_then_cancel_changes_the_loop_and_says_so(phone: Live) -> None:
    loop_id = _loop(phone)
    assert _controls(phone, loop_id) == ["pause", "cancel"]
    assert _control(phone, f"loop:{loop_id}", "pause").json()["outcome"] == "PAUSED"
    assert _status(phone, loop_id) == "PAUSED" and _controls(phone, loop_id) == ["cancel"]
    assert [row["run_id"] for row in _get(phone, "attention")["stopped"]] == [f"loop:{loop_id}"]
    assert all(item["subject_id"] != f"loop:{loop_id}" for item in _get(phone, "notifications")["notifications"])
    assert _control(phone, f"loop:{loop_id}", "cancel").json()["outcome"] == "CANCEL_COMPLETED"
    assert _status(phone, loop_id) == "CANCELLED" and _controls(phone, loop_id) == []
    assert _control(phone, f"loop:{loop_id}", "cancel").json()["outcome"] == "JOB_ALREADY_TERMINAL"


@pytest.mark.parametrize("status", ["WAITING_HUMAN", "FAILED_RECOVERABLE", "PAUSED"])
def test_a_stop_that_waits_for_a_person_is_neither_paused_nor_resumed(phone: Live, status: str) -> None:
    loop_id = _loop(phone, status)
    assert _controls(phone, loop_id) == ["cancel"]
    assert _control(phone, f"loop:{loop_id}", "pause").json()["outcome"] == "PAUSE_UNSUPPORTED"
    assert _control(phone, f"loop:{loop_id}", "resume").json()["outcome"] == "RESUME_UNSUPPORTED"
    assert _status(phone, loop_id) == status


def test_who_may_not_control_changes_nothing(phone: Live) -> None:
    loop_id = _loop(phone)
    watcher, stranger = phone.others["watcher"], phone.others["stranger"]  # type: ignore[attr-defined]
    assert _controls(phone, loop_id, watcher) == []
    assert _control(phone, f"loop:{loop_id}", "cancel", headers=watcher).status_code == 403
    assert _control(phone, f"loop:{loop_id}", "cancel", headers=stranger).status_code == 403
    own = _control(phone, f"loop:{loop_id}", "cancel", headers=stranger, project=phone.other_project)  # type: ignore[attr-defined]
    assert (own.status_code, own.json()["detail"]) == (422, "TARGET_RUN_NOT_FOUND")
    bad = _control(phone, f"loop:{loop_id}", "cancel", headers={**phone.headers, PROOF_HEADER: "wrong"})
    assert bad.status_code == 401
    for unknown in (f"loop:{uuid4()}", "loop:not-an-id"):
        assert _control(phone, unknown, "cancel").json()["detail"] == "TARGET_RUN_NOT_FOUND"
    assert _status(phone, loop_id) == "RUNNING"


def test_a_repeated_intent_is_answered_and_not_applied_again(phone: Live) -> None:
    loop_id, intent = _loop(phone), f"c-{uuid4().hex}"
    first = _control(phone, f"loop:{loop_id}", "pause", intent=intent).json()
    with Session(phone.op_engine) as session, session.begin():
        loop_service.resume_loop(session, loop_id)  # the person at the computer went on
    again = _control(phone, f"loop:{loop_id}", "pause", intent=intent).json()
    assert (first["outcome"], again["outcome"], again["replayed"]) == ("PAUSED", "PAUSED", True)
    assert _status(phone, loop_id) == "RUNNING"
    reused = _control(phone, f"loop:{loop_id}", "cancel", intent=intent)
    assert (reused.status_code, reused.json()["detail"]) == (422, "INTENT_ID_REUSED")


def test_a_run_that_is_held_by_its_step_is_reported_busy(phone: Live) -> None:
    loop_id = _loop(phone)
    with Session(phone.op_engine) as holder, holder.begin():
        loop_service.get_loop_for_update(holder, loop_id)
        assert _control(phone, f"loop:{loop_id}", "cancel").json()["outcome"] == "JOB_BUSY"
    assert _status(phone, loop_id) == "RUNNING"


def test_a_waiting_result_can_not_be_cancelled_as_a_run(phone: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate = _submit(phone, _run_task(phone, monkeypatch)["loop_id"])["candidate_id"]
    assert next(r for r in _get(phone, "attention")["waiting_approval"] if r["run_id"] == candidate)["controls"] == []
    assert _control(phone, candidate, "cancel").json()["outcome"] == "CANCEL_UNSUPPORTED"
    assert _control(phone, candidate, "pause").json()["outcome"] == "PAUSE_UNSUPPORTED"


def test_the_folder_of_a_project_is_the_registered_one_until_it_is_archived_or_gone(phone: Live) -> None:
    other = phone.other_project  # type: ignore[attr-defined]
    folder = phone.tmp / "other"
    assert phone.ports.project_folder(other) == folder.resolve()
    assert phone.ports.project_folder(str(uuid4())) is None
    folder.rmdir()
    assert phone.ports.project_folder(other) is None
    folder.mkdir()
    with phone.op_engine.begin() as connection:
        connection.execute(text("UPDATE projects SET status = 'archived' WHERE id = CAST(:id AS uuid)"), {"id": other})
    assert phone.ports.project_folder(other) is None
