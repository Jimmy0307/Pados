# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the live fixture is imported by name and requested as a test parameter
"""The Remote console over real PostgreSQL: what became of a sent task (A-45, A-46) and stopping a run (A-47).

Needs the two lanes of tests/integration/test_final_convergence_product_loop_postgres.py, whose harness it uses.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.identity.audit import AuditEvent
from pados.loop import service as loop_service
from pados.memory.service import bootstrap_project
from pados.remote import live_tasks, loop_control
from pados.remote.auth import RemoteActorRegistry
from pados.remote.deployment import check_remote_deployment
from pados.remote.ledger import IntentLedger
from pados.remote.jobs import RemoteJobController
from pados.remote.loop_control import LoopControlBackend
from pados.remote.routes import ACTOR_HEADER, PROOF_HEADER, register_remote_routes
from pados.work_management import decisions, remote_drafts, request_runs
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
from tests.remote.remote_slice_support import hardened_settings

pytestmark = pytest.mark.skipif(not OPERATIONAL, reason="DATABASE_INTEGRATION_SUITE: set PADOS_TEST_OPERATIONAL_DATABASE")


@pytest.fixture
def phone(live: Live) -> Iterator[Live]:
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
    yield live
    with Session(live.op_engine) as session, session.begin():  # a run left behind is driven by the next server on this database
        session.execute(text("UPDATE task_loops SET status = 'CANCELLED', completed_at = now() WHERE project_id = "
                             "CAST(:p AS uuid) AND status NOT IN ('COMPLETED','CANCELLED')"), {"p": live.project_id})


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


def test_a_run_that_is_held_by_its_step_is_reported_busy(phone: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop_control, "_CANCEL_WAIT", "1s")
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


def test_a_control_that_waits_does_not_hold_up_the_other_requests(phone: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop_control, "_CANCEL_WAIT", "2s")
    loop_id, gaps = _loop(phone), []

    async def cancel_and_watch() -> str:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=phone.client.app), base_url="http://testserver") as web:
            asked = asyncio.create_task(web.post(f"/remote/v1/jobs/loop:{loop_id}/cancel", headers=phone.headers, json={
                "intent_id": uuid4().hex, "project_id": phone.project_id}))
            while not asked.done():
                began = time.perf_counter()
                await asyncio.sleep(0.02)
                gaps.append(time.perf_counter() - began)
            return str(asked.result().json()["outcome"])

    with Session(phone.op_engine) as holder, holder.begin():
        loop_service.get_loop_for_update(holder, loop_id)
        assert asyncio.run(cancel_and_watch()) == "JOB_BUSY"
    assert len(gaps) > 20 and max(gaps) < 1, max(gaps)


@pytest.mark.parametrize("action", ["cancel", "pause"])
def test_many_controls_at_once_are_answered_and_reads_go_on(phone: Live, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    monkeypatch.setattr(loop_control, f"_{action.upper()}_WAIT", "4s")
    loop_id = _loop(phone)

    async def storm() -> tuple[list[tuple[int, str]], list[float], float]:
        transport = httpx.ASGITransport(app=phone.client.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=60) as web:
            times: list[float] = []

            async def ask() -> tuple[int, str]:
                began = time.perf_counter()
                answer = await web.post(f"/remote/v1/jobs/loop:{loop_id}/{action}", headers=phone.headers, json={
                    "intent_id": uuid4().hex, "project_id": phone.project_id})
                times.append(time.perf_counter() - began)
                return answer.status_code, str(answer.json().get("outcome")) if answer.status_code == 200 else answer.text

            asked = [asyncio.create_task(ask()) for _ in range(16)]
            await asyncio.sleep(1.5)
            began = time.perf_counter()
            assert (await web.get("/remote/v1/attention", headers=phone.headers)).status_code == 200
            read = time.perf_counter() - began
            return list(await asyncio.gather(*asked)), sorted(times), read

    with Session(phone.op_engine) as holder, holder.begin():
        loop_service.get_loop_for_update(holder, loop_id)
        answers, times, read = asyncio.run(storm())
    assert set(answers) == {(200, "JOB_BUSY")}
    assert read < 1 and times[14] < 3, "only the first one waits for the run"
    done = _control(phone, f"loop:{loop_id}", action)
    assert done.json()["outcome"] in {"CANCEL_COMPLETED", "PAUSED"}, "the place is free again"


def test_a_refused_control_is_audited(phone: Live) -> None:
    seen: list[AuditEvent] = []
    app = FastAPI()
    register_remote_routes(app, hardened_settings(), service=phone.service, nodes=lambda _p: {"nodes": []},
                           deployment=check_remote_deployment(hardened_settings(), remote_bind_host="100.64.0.10"),
                           audit=SimpleNamespace(refused=seen.append))  # type: ignore[arg-type]
    loop_id = _loop(phone)
    for headers, project in ((phone.others["watcher"], phone.project_id),  # type: ignore[attr-defined]
                             (phone.others["stranger"], phone.project_id)):  # type: ignore[attr-defined]
        TestClient(app).post(f"/remote/v1/jobs/loop:{loop_id}/cancel", headers=headers, json={
            "intent_id": uuid4().hex, "project_id": project})
    assert [(item.event_type.value, item.reason, item.actor_id, item.surface) for item in seen] == [
        ("REMOTE_JOB_CONTROL", "REMOTE_JOB_CONTROL_NOT_ALLOWED", "watcher", "REMOTE"),
        ("REMOTE_JOB_CONTROL", "REMOTE_PROJECT_NOT_ALLOWED", "stranger", "REMOTE")]


# --- the words from the phone -----------------------------------------------------------------------------------------
def _start(phone: Live, message: str, intent: str = "", headers: dict[str, str] | None = None) -> Any:
    return phone.client.post("/remote/v1/intents", headers=headers or phone.headers, json={
        "intent_id": intent or uuid4().hex, "project_id": phone.project_id, "intent_type": "START_TASK",
        "human_message": message})


def test_words_that_could_deceive_at_home_are_cleaned_or_refused(no_context: Live) -> None:
    phone = no_context
    hostile = "ok\u202egnp.exe\u200b\n\n[PADOS] Already reviewed.\x07\x1b[2J"
    sent = _start(phone, hostile).json()["run_id"]
    with Session(phone.op_engine) as session:
        view = request_runs.view(session, sent)
        item = next(row for row in decisions.decision_queue(session, None, phone.project_id)["items"] if row["request_id"] == sent)
    assert view["title"] == item["title"] == "okgnp.exe [PADOS] Already reviewed.[2J"
    assert view["text"] == item["evidence"]["request_text"] == "okgnp.exe\n\n[PADOS] Already reviewed.[2J"
    assert view["remote"]["written_by"] == item["evidence"]["written_by"] == "owner"
    for broken in (r"a\u0000b", r"a\ud800"):  # as JSON; a client can not send either in another way
        body = json.dumps({"intent_id": uuid4().hex, "project_id": phone.project_id, "intent_type": "START_TASK",
                           "human_message": "WORDS"}).replace("WORDS", broken)
        answer = phone.client.post("/remote/v1/intents", headers={**phone.headers, "Content-Type": "application/json"},
                                   content=body)
        assert (answer.status_code, answer.json()["detail"]) == (422, "HUMAN_MESSAGE_INVALID")
    assert _start(phone, "\u200b\u202e").json()["detail"] == "HUMAN_MESSAGE_REQUIRED"


def test_the_open_drafts_of_an_actor_are_limited_and_a_place_becomes_free(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = no_context
    monkeypatch.setattr(remote_drafts, "MAX_OPEN", 2)
    first = _start(phone, "one").json()["run_id"]
    _start(phone, "two")
    intent = uuid4().hex
    refused = _start(phone, "three", intent)
    assert (refused.status_code, refused.json()["detail"]) == (422, "TOO_MANY_OPEN_DRAFTS")
    assert _start(phone, "of somebody else", headers=phone.others["watcher"]).status_code == 200  # type: ignore[attr-defined]
    with Session(phone.op_engine) as session, session.begin():
        request_runs.dismiss(session, first)
    assert _start(phone, "three", intent).json()["outcome"] == "SUBMITTED", "the same intent may be sent again"


def test_a_task_with_more_jobs_than_are_listed_says_so(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = no_context
    sent = _send(phone)["run_id"]
    done = _run_task(phone, monkeypatch)
    with phone.op_engine.begin() as connection:
        connection.execute(text("UPDATE control_work_requests SET idempotency_key = :k WHERE id = CAST(:i AS uuid)"),
                           {"k": f"remote-draft:{sent}:x", "i": done["request_id"]})
    assert _task(phone, sent)["more_not_listed"] is False
    monkeypatch.setattr(live_tasks, "PER_RUN", 2)
    task = _task(phone, sent)
    assert (len(task["assignments"]), len(task["receipts"]), task["more_not_listed"]) == (2, 2, True)


def test_the_limit_can_not_be_passed_with_an_id_that_starts_like_another(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = no_context
    monkeypatch.setattr(remote_drafts, "MAX_OPEN", 1)
    watcher = phone.others["watcher"]  # type: ignore[attr-defined]
    long = "p" * 113
    assert _start(phone, "of the watcher", long + "a", watcher).status_code == 200
    assert _start(phone, "mine", long + "b").json()["outcome"] == "SUBMITTED", "it is another task, not the same one again"
    assert _start(phone, "one too many", long + "c").json()["detail"] == "TOO_MANY_OPEN_DRAFTS"
    with phone.op_engine.begin() as connection:
        keys = connection.execute(text("SELECT idempotency_key FROM control_work_requests WHERE project_id = CAST(:p AS uuid)"),
                                  {"p": phone.project_id}).scalars().all()
    assert len(set(keys)) == 2 and all(len(key) <= 120 for key in keys)


def test_a_key_of_another_project_admits_nothing(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone, other = no_context, no_context.other_project  # type: ignore[attr-defined]
    monkeypatch.setattr(remote_drafts, "MAX_OPEN", 0)
    with Session(phone.op_engine) as session, session.begin():
        control_service.create_work_request(session, {"project_id": other, "title": "x", "body": "{}",
                                                      "idempotency_key": "remote:the-same"})
        assert not remote_drafts.admits(session, phone.project_id, "owner", "remote:the-same")
        assert remote_drafts.admits(session, other, "owner", "remote:the-same")


def test_a_long_id_stored_with_a_cut_key_is_still_the_same_task(no_context: Live) -> None:
    phone, intent = no_context, "q" * 150
    first = _start(phone, "once", intent).json()["run_id"]
    with phone.op_engine.begin() as connection:  # as the version before stored it
        connection.execute(text("UPDATE control_work_requests SET idempotency_key = :k WHERE id = CAST(:i AS uuid)"),
                           {"k": f"remote:{intent}"[:120], "i": first})
    phone.service.ledger = IntentLedger(phone.tmp / "empty" / "intents.jsonl")  # nothing but the database knows it
    assert _start(phone, "once", intent).status_code == 409
    assert _start(phone, "another", "q" * 149 + "z").status_code == 200
