# SPDX-License-Identifier: AGPL-3.0-only
"""A second computer does approved work: register, authorize, run, lose it midway, recover, and see the receipt.

The node is a process of its own, with TLS, on loopback; the goal, the plan, the approval and the loop are the real
ones on PostgreSQL. Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database at the operational
head). Rows are committed, so use a disposable database.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from pados.compute_node.approval_notice import NOT_COVERED, TargetMode
from pados.compute_node.attachment import JobAttachment
from pados.compute_node.chat_adapter import DeviceChatProvider
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import Dispatch, DispatchState, DispatchStore, TrackedDispatch
from pados.compute_node.enrolment import add_device, authorize_device, available_models
from pados.compute_node.monitor import run_round
from pados.compute_node.receipts import ReceiptLedger
from pados.compute_node.registry import NodeProber
from pados.compute_node.targets import RuleStore, TargetRule
from pados.config import Settings
from pados.db import get_engine, session_scope
from pados.loop import scope_authority
from pados.loop import service as loop_service
from pados.remote.loop_control import LOOP_PREFIX, LoopControlBackend
from pados.step_driver.driver import StepDriver
from pados.step_driver.run_watch import cancel_run
from pados.work_management.http import model_ready
from pados.worker.device_jobs import release_orphan
from tests.integration.device_live_support import (
    ModelStandIn,
    SecondComputer,
    Wire,
    approved_run,
    wait_for,
)
from tests.integration.test_rc2_approval_binding_postgres import _project


@dataclass
class Home:
    settings: Settings
    folder: Path
    second: SecondComputer
    wire: Wire
    model: ModelStandIn
    project_id: str = ""
    loop_id: str = ""
    refused: str = ""

    def query(self, statement: str, **values: Any) -> list[dict[str, Any]]:
        with session_scope(self.settings) as session:
            return [dict(row) for row in session.execute(text(statement), values).mappings()]

    def jobs(self) -> list[dict[str, Any]]:
        return self.query("SELECT * FROM worker_jobs WHERE project_id = CAST(:p AS uuid) ORDER BY queued_at",
                          p=self.project_id)

    def store(self) -> DispatchStore:
        return DispatchStore(load_registry(registry_path(self.settings)).state_dir)

    def sent(self) -> Dispatch | None:
        return next(iter(self.store().recent()), None)

    def step(self) -> dict[str, Any]:
        return loop_service.run_step(self.settings, loop_id=self.loop_id, artifact_root=self.folder / "artifacts",
                                     idempotency_key=f"s-{uuid4()}")

    def step_aside(self) -> threading.Thread:
        def run() -> None:
            try:
                self.step()
            except ValueError as exc:
                self.refused = str(exc)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Home]:
    database_url = os.environ.get("PADOS_RC2_D4_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("set PADOS_RC2_D4_TEST_DATABASE_URL to a dedicated local disposable PostgreSQL database")
    url = make_url(database_url)
    if not str(url.database or "").startswith("pados_rc2_d4_") or url.host not in {"localhost", "127.0.0.1"}:
        pytest.fail("the live device tests require a loopback pados_rc2_d4_* database")
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda _settings, _project_id: 0)
    settings = Settings(_env_file=None, PADOS_ARTIFACT_ROOT=str(tmp_path / "artifacts"), PADOS_PROVIDERS_SETUP=str(tmp_path / "home" / "providers.json"),
                        PADOS_COMPUTE_NODES_CONFIG="", PADOS_DB_NAME=str(url.database), PADOS_DB_HOST=url.host,
                        PADOS_DB_PORT=url.port, PADOS_DB_USER=url.username, PADOS_DB_PASSWORD=url.password)
    with ModelStandIn().running() as model:
        second = SecondComputer(tmp_path / "second", model.port)
        second.start()
        wire = Wire(second.port)
        made = Home(settings, tmp_path, second, wire, model)
        try:
            _prepare(made)
            yield made
        finally:
            model.hold.set()
            if made.loop_id and _loop_status(made) not in {"COMPLETED", "CANCELLED"}:
                with session_scope(settings) as session:  # a step driver of a later test would go on with it
                    loop_service.cancel_loop(session, made.loop_id)
            wire.close()
            second.kill()


def _prepare(home: Home) -> None:
    """A project with an approved plan of one summary, and the device authorized for exactly that project."""
    settings = home.settings
    with session_scope(settings) as session:
        home.project_id = _project(session, home.folder / "project")
    assert not model_ready(settings, home.project_id)
    node, evidence = add_device(settings, home.second.behind(home.wire))
    assert not model_ready(settings, home.project_id)  # registered is not authorized
    authorize_device(settings, node.node_id, projects=(home.project_id,), models=available_models(evidence),
                     evidence=evidence)
    assert model_ready(settings, home.project_id)
    RuleStore(load_registry(registry_path(settings)).state_dir).set(
        "projects", home.project_id, TargetRule(TargetMode.DEVICE_FIRST))
    with session_scope(settings) as session:
        home.loop_id = approved_run(session, settings, home.project_id)


def _assert_done_with_evidence(home: Home, job: dict[str, Any]) -> None:
    assert job["status"] == "SUCCEEDED" and job["result_summary"] == "A short summary."
    assert job["worker_id"] == "device:" + home.second.code.node_id
    evidence = job["usage_metadata"]["measured_execution"]
    assert evidence["measured"] is False and evidence["runtime"] == {"prompt_eval_count": 11, "eval_count": 4}
    registry = load_registry(registry_path(home.settings))
    receipt = ReceiptLedger(registry.state_dir).latest(home.second.code.node_id)
    assert receipt is not None and receipt["receipt_hash"] == evidence["device"]["receipt_hash"]
    assert receipt["work_package_id"] == str(job["id"]) and set(receipt["verification"].values()) == {"VERIFIED"}
    usage = home.query("SELECT provider_id FROM model_usage WHERE worker_job_id = CAST(:j AS uuid)", j=str(job["id"]))
    assert [row["provider_id"] for row in usage] == ["device:" + home.second.code.node_id]
    loop = home.query("SELECT status FROM task_loops WHERE id = CAST(:l AS uuid)", l=home.loop_id)[0]
    assert loop["status"] == "COMPLETED"


def _wait_until_waiting(home: Home) -> None:
    def waiting() -> bool:
        item = home.sent()
        return item is not None and item.state.value == "WAITING_DEVICE"

    wait_for(waiting, "the lost device to be noticed")
    assert home.jobs()[-1]["status"] == "RUNNING"


def test_approved_work_runs_on_the_device(home: Home) -> None:
    home.step()
    job = home.jobs()[0]
    _assert_done_with_evidence(home, job)
    assert "DEVICE_FIRST" in job["routing_explanation"]


def test_a_cut_connection_is_waited_out_and_the_work_runs_once(home: Home) -> None:
    home.model.hold.clear()
    thread = home.step_aside()
    wait_for(lambda: home.model.calls == 1, "the model to be asked")
    home.wire.cut()
    _wait_until_waiting(home)
    home.model.hold.set()
    home.wire.mend()
    thread.join(60)
    assert not home.refused and len(home.jobs()) == 1 and home.model.calls == 1
    _assert_done_with_evidence(home, home.jobs()[0])


def test_a_killed_device_reports_interrupted_and_a_new_attempt_succeeds(home: Home) -> None:
    home.model.hold.clear()
    thread = home.step_aside()
    wait_for(lambda: home.model.calls == 1, "the model to be asked")
    home.second.kill()
    _wait_until_waiting(home)
    home.model.hold.set()
    home.second.start()
    thread.join(60)
    first = home.jobs()[0]
    assert (first["status"], first["error_code"]) == ("FAILED", "JOB_INTERRUPTED:NODE_RESTARTED")
    item = home.sent()
    assert item is not None and item.state.value == "INTERRUPTED"
    assert _loop_status(home) == "RUNNING"  # a step that only reads may be tried once more, as a new job
    home.step()
    assert len(home.jobs()) == 2 and home.model.calls == 2
    _assert_done_with_evidence(home, home.jobs()[1])


def test_work_can_be_cancelled_while_the_device_is_away(home: Home) -> None:
    home.model.hold.clear()
    thread = home.step_aside()
    wait_for(lambda: home.model.calls == 1, "the model to be asked")
    home.wire.cut()
    _wait_until_waiting(home)
    with session_scope(home.settings) as session:
        loop_service.cancel_loop(session, home.loop_id)
    thread.join(60)
    assert not thread.is_alive() and home.jobs()[0]["status"] == "CANCELLED"
    assert home.refused.startswith("LOOP_NOT_RUNNING")  # the ended step cannot continue a cancelled loop
    item = home.sent()
    assert item is not None and item.state.value == "CANCEL_PENDING"
    home.wire.mend()
    run_round(home.settings, release_orphan)  # the device is back: it is told
    item = home.sent()
    assert item is not None and item.state.value == "CANCELLED"


class _Gone(BaseException):
    """This process ends at the worst moment: the device has the work, and nobody waits for the result."""


def test_a_restart_here_picks_the_same_work_up_again(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        def ends(self: TrackedDispatch, record: dict[str, Any]) -> None:
            original(self, record)
            raise _Gone

        original = TrackedDispatch.running
        patch.setattr(TrackedDispatch, "running", ends)
        with pytest.raises(_Gone):
            home.step()
    assert home.jobs()[0]["status"] == "RUNNING"
    item = home.sent()
    assert item is not None and item.open
    home.store().save(replace(item, updated_at=(datetime.now(UTC) - timedelta(minutes=5)).isoformat()))
    home.query("UPDATE worker_jobs SET started_at = now() - interval '5 minutes' WHERE id = CAST(:j AS uuid) RETURNING id",
               j=home.jobs()[0]["id"])
    run_round(home.settings, release_orphan)
    assert home.jobs()[0]["status"] == "ROUTED"
    home.step()
    assert len(home.jobs()) == 1 and home.model.calls == 1
    _assert_done_with_evidence(home, home.jobs()[0])


@pytest.mark.parametrize("before_the_file", [True, False])
def test_a_server_that_took_the_work_over_is_not_an_orphan(home: Home, monkeypatch: pytest.MonkeyPatch,
                                                           before_the_file: bool) -> None:
    """The file of an earlier server is old and says WAITING_DEVICE. The new sender follows the work from its first moment."""
    home.model.hold.clear()
    first = _driver(home)
    try:
        wait_for(lambda: home.model.calls == 1, "the model to be asked")
    finally:
        first.stop()
    item = home.sent()
    assert item is not None and home.jobs()[0]["status"] == "ROUTED"
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    home.store().save(replace(item, state=DispatchState.WAITING_DEVICE, waiting_since=old, updated_at=old))
    home.wire.cut()
    if before_the_file:  # the job is claimed, and the file is not touched yet
        run, looked = DeviceChatProvider.run, []

        def slow(self: DeviceChatProvider, prompt: str) -> str:
            run_round(home.settings, release_orphan)
            looked.append(home.jobs()[0]["status"])
            return run(self, prompt)

        monkeypatch.setattr(DeviceChatProvider, "run", slow)
    thread = home.step_aside()
    wait_for(lambda: home.jobs()[0]["status"] == "RUNNING", "the work to be taken over")
    if before_the_file:
        wait_for(lambda: bool(looked), "the look")
        assert looked == ["RUNNING"]
    else:
        def touched() -> bool:
            now = home.sent()
            return now is not None and now.updated_at > old

        wait_for(touched, "the file to say that somebody follows", 5)
        home.query("UPDATE worker_jobs SET started_at = now() - interval '1 hour' WHERE id = CAST(:j AS uuid) RETURNING id",
                   j=home.jobs()[0]["id"])
        run_round(home.settings, release_orphan)
        assert home.jobs()[0]["status"] == "RUNNING"
    home.model.hold.set()
    home.wire.mend()
    thread.join(60)
    assert len(home.jobs()) == 1 and home.model.calls == 1
    _assert_done_with_evidence(home, home.jobs()[0])


def test_a_device_that_lies_about_its_record_is_not_believed(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    follow = JobAttachment.follow
    monkeypatch.setattr(JobAttachment, "follow", lambda self: {**follow(self), "model_id": "other/model@1"})
    home.step()
    assert (home.jobs()[0]["status"], home.jobs()[0]["error_code"]) == ("FAILED", "NODE_RECEIPT_INVALID")


def _driver(home: Home) -> StepDriver:
    made = StepDriver(home.settings, session_scope, scan_seconds=0.1)
    made.start()
    return made


def _loop_status(home: Home) -> str:
    return str(home.query("SELECT status FROM task_loops WHERE id = CAST(:l AS uuid)", l=home.loop_id)[0]["status"])


def test_a_restarted_server_reattaches_through_the_step_driver(home: Home) -> None:
    home.model.hold.clear()
    first = _driver(home)
    try:
        wait_for(lambda: home.model.calls == 1, "the model to be asked")
    finally:
        first.stop()
    item = home.sent()
    assert item is not None and item.open and home.jobs()[0]["status"] == "ROUTED"  # the device keeps working
    second = _driver(home)
    try:
        home.model.hold.set()
        wait_for(lambda: _loop_status(home) == "COMPLETED", "the run to finish", 60)
    finally:
        second.stop()
    assert len(home.jobs()) == 1 and home.model.calls == 1
    _assert_done_with_evidence(home, home.jobs()[0])


@pytest.mark.parametrize("surface", ["home", "phone"])
def test_cancelling_a_run_ends_the_job_on_the_device(home: Home, surface: str) -> None:
    home.model.hold.clear()
    driver = _driver(home)
    try:
        wait_for(lambda: home.model.calls == 1, "the model to be asked")
        if surface == "home":
            cancel_run(home.settings, home.loop_id, session_factory=session_scope)
        else:
            phone = LoopControlBackend(get_engine(home.settings), lambda _run: None)
            assert phone.request_cancel(LOOP_PREFIX + home.loop_id, "owner")

        def ended() -> bool:
            item = home.sent()
            return item is not None and item.state.value == "CANCELLED"

        wait_for(ended, "the device to be told")
    finally:
        driver.stop()
    assert (home.jobs()[0]["status"], _loop_status(home)) == ("CANCELLED", "CANCELLED")
    item, registry = home.sent(), load_registry(registry_path(home.settings))
    assert item is not None
    node, prober = registry.get(item.node_id), NodeProber(registry)
    with prober.boundary.resolved({node.auth_ref}, authorized_refs={node.auth_ref}) as values:
        client = prober.client(node, values[node.auth_ref].reveal())
        assert client.job(str(item.device_job_id))["state"] == "CANCELLED"
        client.close()


def test_a_rule_widened_after_the_approval_sends_nothing(home: Home) -> None:
    rules = RuleStore(load_registry(registry_path(home.settings)).state_dir)
    said = home.query("SELECT proposal_summary FROM control_approvals WHERE project_id = CAST(:p AS uuid) "
                      "AND subject_kind = 'WORK_ROUTE'", p=home.project_id)[0]["proposal_summary"]
    assert "Second computer" in said and said.endswith(
        f"{home.second.code.node_id} certificate sha256 {home.second.code.fingerprint}")
    with session_scope(home.settings) as session:
        loop_service.cancel_loop(session, home.loop_id)
        rules.set("projects", home.project_id, TargetRule(TargetMode.LOCAL_ONLY))
        home.loop_id = approved_run(session, home.settings, home.project_id)
    rules.set("projects", home.project_id, TargetRule(TargetMode.DEVICE_FIRST))
    with pytest.raises((PermissionError, ValueError), match=NOT_COVERED):
        home.step()
    assert home.jobs() == [] and home.model.calls == 0 and home.sent() is None
