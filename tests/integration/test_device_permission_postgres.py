# SPDX-License-Identifier: AGPL-3.0-only
"""What the owner takes back counts at once, also for work a device already has.

Each change is made at the four moments that matter: after the work was routed and before it is sent, while the device
works, while the device is away, and after its answer arrived. Real PostgreSQL, a device in its own process, TLS.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from pados.compute_node.approval_notice import TargetMode, approved_devices
from pados.compute_node.attachment import JobAttachment
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import DispatchState
from pados.compute_node.enrolment import remove_device, revoke_device
from pados.compute_node.monitor import run_round
from pados.compute_node.registry import NodeProber
from pados.compute_node.targets import RuleStore, TargetRule
from pados.db import get_engine, session_scope
from pados.product_loop.device_approval import approval_reader
from pados.schedules import store
from pados.schedules.firing import Firing
from pados.work_management import request_runs
from pados.worker.device_jobs import release_orphan
from tests.integration.device_live_support import wait_for
from tests.integration.test_device_live_postgres import Home, home  # noqa: F401 - the fixture

Change = Callable[[Home], None]


def _revoke(place: Home) -> None:
    revoke_device(place.settings, place.second.code.node_id)


def _remove(place: Home) -> None:
    remove_device(place.settings, place.second.code.node_id)


def _keep_here(place: Home) -> None:
    RuleStore(load_registry(registry_path(place.settings)).state_dir).set(
        "projects", place.project_id, TargetRule(TargetMode.LOCAL_ONLY))


def _approval(change: str) -> Change:
    def made(place: Home) -> None:
        place.query(f"UPDATE control_approvals SET {change} WHERE id = (SELECT approval_id FROM worker_jobs "
                   "WHERE project_id = CAST(:p AS uuid) LIMIT 1) RETURNING id", p=place.project_id)

    return made


def _raise_level(place: Home) -> None:
    place.query("UPDATE projects SET classification = 'CONFIDENTIAL' WHERE id = CAST(:p AS uuid) RETURNING id",
               p=place.project_id)


CHANGES: list[Any] = [
    pytest.param(_revoke, "DEVICE_NOT_AUTHORIZED", id="revoke"),
    pytest.param(_remove, "DEVICE_NOT_REGISTERED", id="remove"),
    pytest.param(_keep_here, "DEVICE_EXCLUDED_BY_RULE", id="only-this-computer"),
    pytest.param(_approval("status = 'CANCELLED'"), "APPROVAL_REVOKED", id="approval-revoked"),
    pytest.param(_approval("expires_at = now() - interval '1 second'"), "APPROVAL_EXPIRED", id="approval-expired"),
    pytest.param(_raise_level, "DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION", id="level-raised"),
]


def _ended(place: Home, code: str) -> None:
    [job] = place.jobs()
    assert (job["status"], job["error_code"]) == ("FAILED", code)
    assert "A short summary." not in str(job["result_summary"])


def _device_job_state(place: Home) -> str:
    item, registry = place.sent(), load_registry(registry_path(place.settings))
    assert item is not None
    node, prober = registry.get(item.node_id), NodeProber(registry)
    with prober.boundary.resolved({node.auth_ref}, authorized_refs={node.auth_ref}) as values:
        client = prober.client(node, values[node.auth_ref].reveal())
        try:
            return str(client.job(str(item.device_job_id))["state"])
        finally:
            client.close()


@pytest.mark.parametrize(("change", "code"), CHANGES)
def test_a_change_after_routing_sends_nothing(home: Home, monkeypatch: pytest.MonkeyPatch, change: Change,  # noqa: F811
                                              code: str) -> None:
    follow = JobAttachment.follow

    def late(self: JobAttachment) -> dict[str, Any]:
        change(home)
        return follow(self)

    monkeypatch.setattr(JobAttachment, "follow", late)
    home.step()
    assert home.model.calls == 0
    _ended(home, code)


@pytest.mark.parametrize(("change", "code"), CHANGES)
def test_a_change_while_the_device_works_ends_the_work_there(home: Home, change: Change, code: str) -> None:  # noqa: F811
    home.model.hold.clear()
    thread = home.step_aside()
    wait_for(lambda: home.model.calls == 1, "the model to be asked")
    change(home)
    thread.join(20)
    assert not thread.is_alive()  # the model never answered: the change alone ended it
    _ended(home, code)
    item = home.sent()
    assert item is not None and (item.state, item.code) == (DispatchState.CANCELLED, code)
    if change is not _remove:
        assert _device_job_state(home) == "CANCELLED"


@pytest.mark.parametrize(("change", "code"), [CHANGES[0], CHANGES[2], CHANGES[3]])
def test_a_change_while_the_device_is_away_is_told_when_it_is_back(home: Home, change: Change, code: str) -> None:  # noqa: F811
    home.model.hold.clear()
    thread = home.step_aside()
    wait_for(lambda: home.model.calls == 1, "the model to be asked")
    home.wire.cut()

    def waiting() -> bool:
        item = home.sent()
        return item is not None and item.state is DispatchState.WAITING_DEVICE

    wait_for(waiting, "the lost device to be noticed")
    change(home)
    thread.join(20)
    assert not thread.is_alive()
    _ended(home, code)
    item = home.sent()
    assert item is not None and (item.state, item.code) == (DispatchState.CANCEL_PENDING, code)
    home.wire.mend()
    run_round(home.settings, release_orphan)
    item = home.sent()
    assert item is not None and item.state is DispatchState.CANCELLED and _device_job_state(home) == "CANCELLED"


@pytest.mark.parametrize(("change", "code"), CHANGES)
def test_an_answer_that_arrives_after_the_change_is_not_accepted(home: Home, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                                 change: Change, code: str) -> None:
    fetch = JobAttachment.artifact

    def late(self: JobAttachment, *args: Any) -> Any:
        found = fetch(self, *args)
        change(home)
        return found

    monkeypatch.setattr(JobAttachment, "artifact", late)
    home.step()
    _ended(home, code)
    assert not list((home.folder / "artifacts").rglob("stdout.txt"))


@pytest.mark.parametrize("answer", ["bad\x00text", "bad\x1b[2Jtext"])
def test_control_characters_end_the_job_with_a_code(home: Home, answer: str) -> None:  # noqa: F811
    home.model.answer = answer
    home.step()
    _ended(home, "DEVICE_ANSWER_NOT_PLAIN_TEXT")


@pytest.mark.parametrize(("change", "refusal"), [
    (None, None), ("status = 'CANCELLED'", "APPROVAL_REVOKED"), ("status = 'PENDING'", "APPROVAL_NOT_APPROVED"),
    ("expires_at = now() - interval '1 second'", "APPROVAL_EXPIRED")])
def test_the_product_loop_reads_the_approval_as_it_is_now(home: Home, change: str | None, refusal: str | None) -> None:  # noqa: F811
    [row] = home.query("SELECT id FROM control_approvals WHERE project_id = CAST(:p AS uuid) "
                       "AND subject_kind = 'WORK_ROUTE'", p=home.project_id)
    approval = str(row["id"])
    if change is not None:
        home.query(f"UPDATE control_approvals SET {change} WHERE id = CAST(:a AS uuid) RETURNING id", a=approval)
    engine = get_engine(home.settings)
    try:
        read = approval_reader(engine)
        now = read(approval, home.project_id)
        assert now.refusal == refusal
        assert [name.split(" ")[0] for name in approved_devices(now.summary).names] == [home.second.code.node_id]
        for reference, project in ((None, home.project_id), (str(uuid4()), home.project_id), (approval, str(uuid4()))):
            other = read(reference, project)
            assert (other.summary, other.refusal) == ("", "APPROVAL_NOT_APPROVED")
        if change is None:
            home.query("UPDATE projects SET status = 'ARCHIVED' WHERE id = CAST(:p AS uuid) RETURNING id", p=home.project_id)
            assert read(approval, home.project_id).refusal == "PROJECT_NOT_ACTIVE"
    finally:
        engine.dispose()


def test_the_approval_of_scheduled_work_names_the_device_too(home: Home) -> None:  # noqa: F811
    """A schedule asks by itself; its long title and its own note must not push out or replace the line that counts."""
    asking, now = Firing(home.settings, session_scope, None), datetime(2027, 1, 4, 0, 30, tzinfo=UTC)
    with session_scope(home.settings) as session:
        made = store.create(session, home.project_id, store.ScheduleCreate(
            title="t" * request_runs.TITLE_MAX, text="Say what it means. " * 80, work_kind="SUMMARIZE", trigger="TIME", repeat="DAILY",
            at="08:00", time_zone="Asia/Taipei", idempotency_key=str(uuid4())), now=now, model_ready=True, bind=None,
            lookup=lambda _document: {})
    [row] = [row for row in asking.due(now + timedelta(days=1)) if row["id"] == made["id"]]
    assert asking.fire_time(row, now + timedelta(days=1)) == "ASKED"
    [run] = home.query("SELECT request_id::text AS id FROM work_schedule_runs WHERE schedule_id = CAST(:s AS uuid)", s=made["id"])
    with session_scope(home.settings) as session:
        said = str(request_runs.view(session, run["id"])["approval"]["proposal_summary"])
    assert said.startswith("Asked by a schedule (ttt") and len(said) <= 4000
    code = home.second.code
    assert approved_devices(said).names == {f"{code.node_id} certificate sha256 {code.fingerprint}"}
