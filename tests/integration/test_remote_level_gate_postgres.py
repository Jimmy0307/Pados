# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the fixtures are imported by name and requested as test parameters
"""What a phone may read of a project above INTERNAL, against PostgreSQL (operational and proof lanes).

One word is written into every stored text of a project. While the project is internal the phone sees it; after the project
is raised no Remote GET and no notification holds it. The routes come from the application, so a new one is walked too.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.enterprise.classification import DataClassification
from pados.product_loop.authorization import product_dispatch_hash
from pados.product_loop.maker import FileDirectMaker
from pados.product_loop.schemas import GoalRequest
from pados.product_loop.service import ProductLoopService
from pados.product_loop.validation import FileValidator
from pados.remote.auth import RemoteActorRegistry
from pados.remote.staging import StagingArea
from pados.remote.routes import ACTOR_HEADER, PROOF_HEADER
from pados.work_management import request_runs
from pados.work_management.request_runs import WorkAsk
from tests.integration import test_final_convergence_product_loop_postgres as convergence
from tests.integration.test_final_convergence_product_loop_postgres import (  # noqa: F401
    OPERATIONAL,
    Live,
    _run_task,
    _step_up,
    _submit,
    live,
)
from tests.integration.test_p6_21g_state_integration import _request
from tests.integration.test_remote_live_tasks_postgres import _get, _loop, _send, no_context, phone  # noqa: F401

pytestmark = pytest.mark.skipif(not OPERATIONAL, reason="DATABASE_INTEGRATION_SUITE: set PADOS_TEST_OPERATIONAL_DATABASE")
MARK = "Zirconmerger"


def _write(phone: Live, statement: str, **values: Any) -> None:
    with phone.op_engine.begin() as connection:
        connection.execute(text(statement), {"p": phone.project_id, "m": MARK, **values})


def _level(phone: Live, level: str) -> None:
    _write(phone, "UPDATE projects SET classification = :l WHERE id = CAST(:p AS uuid)", l=level)


def _proof_run(phone: Live) -> str:
    """A real run of the product loop that waits for a person; it lives in the proof store."""
    root = phone.tmp / "workspace"
    asked = _request(root, scope_id=phone.project_id, content="def result():\n    return 'good'\n").model_dump(mode="json")
    asked = {**asked, "goal": f"Prepare the {MARK} file", "human_gate": True,
             "changes": [{**asked["changes"][0], "path": f"{MARK}.py"}],
             "acceptance_criteria": [{**item, "target_path": f"{MARK}.py"} for item in asked["acceptance_criteria"]]}
    request = GoalRequest.model_validate(asked)
    with Session(phone.op_engine) as session, session.begin():
        row = control_service.create_approval(session, {
            "project_id": phone.project_id, "proposal_hash": product_dispatch_hash(request), "proposal_summary": MARK,
            "idempotency_key": uuid4().hex})
        control_service.decide_approval(session, str(row["id"]), version=int(row["version"]), status="APPROVED",
                                        reason=MARK, idempotency_key=uuid4().hex)
    service = ProductLoopService(maker=FileDirectMaker(root), validator=FileValidator(), state_gateway=phone.ports.gateway)
    report = asyncio.run(service.execute(request.model_copy(update={"approval_ref": str(row["id"])})))
    assert report.status.value == "HUMAN_REVIEW_REQUIRED", report
    return str(report.run_id)


@pytest.fixture
def marked(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    """A project with a draft, a run, a result, a product-loop run and a refused upload, and the word in all their texts."""
    phone = no_context
    sent = _send(phone, f"Read the {MARK} notes")["run_id"]
    monkeypatch.setattr(convergence, "ORIGINAL_INTENT", f"Find every {MARK} reference")  # the graph shows the envelope
    done = _run_task(phone, monkeypatch)
    _write(phone, "UPDATE control_work_requests SET idempotency_key = :k, title = :m WHERE id = CAST(:i AS uuid)",
           k=f"remote-draft:{sent}:x", i=done["request_id"])
    _write(phone, "INSERT INTO worker_job_artifacts (id, job_id, project_id, artifact_type, path, sha256) "
                  "SELECT gen_random_uuid(), i.job_id, CAST(:p AS uuid), 'output:' || :m || '.md', :m, :h "
                  "FROM task_loop_iterations i WHERE i.loop_id = CAST(:l AS uuid)", l=done["loop_id"], h="ab" * 32)
    candidate = _submit(phone, done["loop_id"])["candidate_id"]
    loop_id = _loop(phone)
    _write(phone, "UPDATE projects SET name = :m || left(id::text, 8) WHERE id = CAST(:p AS uuid)")
    _write(phone, "UPDATE control_work_requests SET title = :m WHERE project_id = CAST(:p AS uuid)")
    _write(phone, "UPDATE task_goals SET objective = :m WHERE project_id = CAST(:p AS uuid)")
    _write(phone, "UPDATE task_plan_steps s SET title = :m, description = :m FROM task_plans l JOIN task_goals g "
                  "ON g.id = l.task_goal_id WHERE s.task_plan_id = l.id AND g.project_id = CAST(:p AS uuid)")
    _write(phone, "UPDATE worker_jobs SET error_code = :m, result_summary = :m, routing_explanation = :m "
                  "WHERE project_id = CAST(:p AS uuid)")
    _write(phone, "UPDATE task_loop_iterations SET decision_reason = :m WHERE loop_id IN "
                  "(SELECT id FROM task_loops WHERE project_id = CAST(:p AS uuid))")
    _write(phone, "UPDATE control_approvals SET proposal_summary = :m WHERE project_id = CAST(:p AS uuid)")
    run_id = _proof_run(phone)
    phone.service.staging = StagingArea(phone.tmp / "uploads", project_ceiling=lambda _p: DataClassification.PUBLIC)
    upload = phone.client.post("/remote/v1/uploads", headers=phone.headers, content=b"MZ not a text", params={
        "project_id": phone.project_id, "name": f"{MARK}.pdf", "classification": "internal"})
    assert upload.status_code == 200, upload.text
    assert upload.json()["state"] == "QUARANTINED"
    yield {"sent": sent, "candidate": candidate, "loop": f"loop:{loop_id}", "run": run_id,
           "upload": upload.json()["staged_id"]}


def _paths(phone: Live, marked: dict[str, str]) -> list[str]:
    """Every GET of the Remote surface, with every id that fits its parameter."""
    given = {"run_id": [marked["candidate"], marked["loop"], marked["run"]], "staged_id": [marked["upload"]]}
    found: list[str] = []
    for route in phone.client.app.routes:  # type: ignore[attr-defined]
        if isinstance(route, APIRoute) and "GET" in route.methods and route.path.startswith("/remote/v1"):
            names = [name for name in given if f"{{{name}}}" in route.path]
            assert "{" not in route.path or names, f"say here which ids {route.path} takes"
            found += [route.path.replace(f"{{{names[0]}}}", value) for value in given[names[0]]] if names else [route.path]
    return found


def _holding(phone: Live, marked: dict[str, str]) -> set[str]:
    holding = set()
    for path in _paths(phone, marked):
        answer = phone.client.get(path, headers=phone.headers)
        assert answer.status_code in {200, 404, 503}, (path, answer.text)
        if MARK.lower() in answer.text.lower():
            holding.add(path.removeprefix("/remote/v1/"))
    return holding


def test_no_stored_text_of_a_raised_project_reaches_the_phone(no_context: Live, marked: dict[str, str]) -> None:
    phone = no_context
    before = _holding(phone, marked)  # the word is where a person may read it, so its absence below means something
    assert before >= {"attention", "work-map", "mission-control", "jobs", "notifications", "approvals",
                      f"jobs/{marked['candidate']}", f"jobs/{marked['loop']}", f"jobs/{marked['run']}",
                      f"jobs/{marked['candidate']}/graph", f"uploads/{marked['upload']}"}
    for level in ("confidential", "restricted"):
        _level(phone, level)
        assert _holding(phone, marked) == set(), level
        asked = phone.client.post("/remote/v1/intents", headers=phone.headers, json={
            "intent_id": uuid4().hex, "project_id": phone.project_id, "intent_type": "QUERY_STATUS"})
        assert asked.status_code == 200 and MARK not in asked.text
    assert MARK not in (phone.tmp / "ledger" / "intents.jsonl").read_text(encoding="utf-8").replace(
        f"Read the {MARK} notes", "")
    task = next(row for row in _get(phone, "work-map")["tasks"] if row["request_id"] == marked["sent"])
    assert task["stage"] and task["assignments"][0]["job_id"] and task["created_at"], "the state itself is still shown"
    assert _get(phone, "attention")["project_names"] == {phone.project_id: None}
    _level(phone, "internal")
    assert _holding(phone, marked) == before


def test_a_level_frozen_into_the_work_still_counts_after_the_project_was_lowered(no_context: Live) -> None:
    phone = no_context
    _level(phone, "confidential")
    sent, loop_id = _send(phone, f"Read the {MARK} notes")["run_id"], _loop(phone)
    _level(phone, "internal")
    views = _get(phone, "work-map")
    task = next(row for row in views["tasks"] if row["request_id"] == sent)
    assert (task["original_intent"], task["classification"].lower()) == (None, "confidential")
    assert next(row for row in views["runs"] if row["run_id"] == f"loop:{loop_id}")["goal"] is None
    fresh = _send(phone, "Read the public notes")["run_id"]
    assert next(row for row in _get(phone, "work-map")["tasks"] if row["request_id"] == fresh)["original_intent"] == (
        "Read the public notes")


def test_a_completion_made_under_a_higher_level_keeps_its_steps_at_home(no_context: Live) -> None:
    phone = no_context
    sent = _send(phone, "Read the notes")["run_id"]
    _level(phone, "restricted")
    with Session(phone.op_engine) as session, session.begin():
        request_runs.ask(session, phone.project_id, WorkAsk(title=MARK, work_kind="CHECK_LINKS", idempotency_key="k",
                                                            draft_id=sent), scope_version=0, model_ready=False, bind=None)
    _level(phone, "internal")
    assert next(row for row in _get(phone, "work-map")["tasks"] if row["request_id"] == sent)["original_intent"] is None


# --- who may ask can change between two polls -------------------------------------------------------------------------
def _actors(phone: Live, **change: Any) -> None:
    row = {"actor_id": "owner", "credential_hash": hashlib.sha256(phone.headers[PROOF_HEADER].encode()).hexdigest(),
           "projects": [phone.project_id], "may_approve": True, "may_control_jobs": True,
           "presence_credentials": [phone.authenticator.descriptor("owner-phone")]}
    phone.service.registry = RemoteActorRegistry.from_mapping({"actors": [{**row, **change}]})


def test_a_reduced_actor_loses_it_with_the_next_poll(no_context: Live) -> None:
    phone = no_context
    loop_id = _loop(phone)
    body = {"intent_id": uuid4().hex, "project_id": phone.project_id}
    assert _get(phone, "jobs")["jobs"][0]["controls"]
    _actors(phone, may_control_jobs=False)
    assert all(row["controls"] == [] for row in _get(phone, "jobs")["jobs"])
    refused = phone.client.post(f"/remote/v1/jobs/loop:{loop_id}/cancel", headers=phone.headers, json=body)
    assert (refused.status_code, refused.json()["detail"]) == (403, "REMOTE_JOB_CONTROL_NOT_ALLOWED")
    _actors(phone, projects=[])
    assert json.dumps([_get(phone, name) for name in ("work-map", "attention", "notifications")]).count(phone.project_id) == 0
    assert phone.client.get(f"/remote/v1/jobs/loop:{loop_id}", headers=phone.headers).status_code == 404
    sent = phone.client.post("/remote/v1/intents", headers=phone.headers, json={
        **body, "intent_type": "START_TASK", "human_message": "x"})
    assert (sent.status_code, sent.json()["detail"]) == (403, "REMOTE_PROJECT_NOT_ALLOWED")


def test_a_revoked_or_replaced_actor_is_out_with_the_next_poll(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = no_context
    candidate = _submit(phone, _run_task(phone, monkeypatch)["loop_id"])["candidate_id"]
    ref = next(row["approval_ref"] for row in _get(phone, "attention")["waiting_approval"] if row["run_id"] == candidate)
    headers, proof = _step_up(phone, ref)  # signed in, with a fresh proof in the hand
    _actors(phone, credential_hash=hashlib.sha256(b"another").hexdigest())
    decision = {"intent_id": uuid4().hex, "project_id": phone.project_id, "target_run_id": candidate,
                "step_up_proof": proof}
    assert phone.client.post(f"/remote/v1/approvals/{ref}/approve", headers=headers, json=decision).status_code == 401
    phone.service.registry = RemoteActorRegistry([])
    for path in ("attention", "work-map", "notifications", "jobs"):
        assert phone.client.get(f"/remote/v1/{path}", headers=headers).status_code == 401
    _actors(phone, may_approve=False)
    refused = phone.client.post(f"/remote/v1/approvals/{ref}/approve", headers=headers, json=decision)
    assert refused.json().get("outcome") == "ACTOR_NOT_AUTHORIZED"
    assert _get(phone, "attention")["waiting_approval"], "nothing was decided"


def test_an_expired_session_handle_decides_nothing(no_context: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = no_context
    candidate = _submit(phone, _run_task(phone, monkeypatch)["loop_id"])["candidate_id"]
    ref = next(row["approval_ref"] for row in _get(phone, "attention")["waiting_approval"] if row["run_id"] == candidate)
    headers, proof = _step_up(phone, ref)
    _write(phone, "UPDATE remote_step_up_sessions SET expires_at = issued_at - interval '23 hours', "
                  "issued_at = issued_at - interval '1 day' WHERE actor_id = 'owner'")
    answer = phone.client.post(f"/remote/v1/approvals/{ref}/approve", headers=headers, json={
        "intent_id": uuid4().hex, "project_id": phone.project_id, "target_run_id": candidate, "step_up_proof": proof})
    assert answer.status_code in {401, 403}, answer.text
    assert any(row["run_id"] == candidate for row in _get(phone, "attention")["waiting_approval"])


def test_an_actor_of_the_identity_store_has_no_access_here(phone: Live) -> None:
    """Sign-in with OIDC gives a cookie for ``/identity/v1``. The Remote surface reads its own two headers and nothing else."""
    for headers in ({}, {ACTOR_HEADER: "owner"}, {"Authorization": f"Bearer {phone.headers[PROOF_HEADER]}"}):
        answer = phone.client.get("/remote/v1/attention", headers=headers, cookies={"pados_actor": "a" * 64})
        assert (answer.status_code, answer.json()["detail"]) == (401, "REMOTE_AUTH_REQUIRED")
