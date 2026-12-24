# SPDX-License-Identifier: AGPL-3.0-only
"""The database here is away while a device works: asked again for a while through the wiring that the worker uses, and
until the permission is read nothing is sent and no answer is taken."""
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from device_support import PROJECT_A, Device, approved_for, device_chat, home_settings, serving, set_up
from sqlalchemy.exc import DataError, OperationalError

from pados.compute_node import attachment, chat_adapter
from pados.compute_node.chat_adapter import DeviceCallFailed, DeviceWork
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import DispatchState, DispatchStore
from pados.compute_node.enrolment import add_device, authorize_device, available_models
from pados.compute_node.failures import NotAllowed, RecordsAway
from pados.compute_node.permission import UNREADABLE, SendPermission, Standing
from pados.compute_node.registry import NodeClient, NodeClientError
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.operability.database_away import DATABASE_UNAVAILABLE, database_is_away
from pados.project_knowledge.errors import KnowledgeError
from pados.worker import device_jobs

FOREVER = 10**9


class _Server(Exception):
    """An error as the driver gives it: with the code of the server, or without one when no server answered."""

    def __init__(self, sqlstate: str | None) -> None:
        super().__init__("text of the driver")
        self.sqlstate = sqlstate


def _error(sqlstate: str | None = None) -> OperationalError:
    return OperationalError("SELECT 1", {}, _Server(sqlstate))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return home_settings(tmp_path)


@pytest.fixture
def device(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Device]:
    monkeypatch.setattr(chat_adapter, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(chat_adapter, "RETRY_SECONDS", 0.05)
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        node, evidence = add_device(settings, code)
        authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence),
                         evidence=evidence)
        yield running


def _work(device: Device) -> DeviceWork:
    return DeviceWork("job-1", device.code.node_id, PROJECT_A, DataClassification.INTERNAL, 20)


def _away_from(good: Standing, first: int, times: int) -> Callable[[], Standing]:
    """The records answer, except to question number ``first`` and the ones after it."""
    asked = [0]

    def standing() -> Standing:
        asked[0] += 1
        if first <= asked[0] < first + times:
            raise _error()
        return good

    return standing


def _state(settings: Settings, device: Device) -> DispatchState | None:
    item = DispatchStore(load_registry(registry_path(settings)).state_dir).load(_work(device).request_id)
    return None if item is None else item.state


@pytest.mark.parametrize("first", [1, 2, 3, 4])
def test_a_short_outage_at_any_look_at_the_permission_changes_nothing(device: Device, settings: Settings, first: int) -> None:
    standing = _away_from(approved_for(settings, _work(device)), first, 2)
    assert device_chat(settings, _work(device), standing=standing).run("text")
    assert _state(settings, device) is DispatchState.SUCCEEDED and len(device.runtime.jobs._jobs) == 1


def test_nothing_is_sent_when_the_records_stay_away_from_the_start(device: Device, settings: Settings) -> None:
    provider = device_chat(settings, _work(device), standing=_away_from(approved_for(settings, _work(device)), 1, FOREVER))
    provider.reattach_seconds = 0.2
    with pytest.raises(DeviceCallFailed, match=DATABASE_UNAVAILABLE):
        provider.run("text")
    assert not device.runtime.jobs._jobs and _state(settings, device) is None


@pytest.mark.parametrize(("reachable", "state"), [(True, DispatchState.CANCELLED), (False, DispatchState.CANCEL_PENDING)])
def test_an_outage_that_stays_ends_the_job_on_the_device_now_or_later(
        device: Device, settings: Settings, monkeypatch: pytest.MonkeyPatch, reachable: bool, state: DispatchState) -> None:
    def cut(*_: object) -> dict[str, object]:
        raise NodeClientError("NODE_OFFLINE")

    if not reachable:
        monkeypatch.setattr(NodeClient, "cancel", cut)
    provider = device_chat(settings, _work(device), standing=_away_from(approved_for(settings, _work(device)), 3, FOREVER))
    provider.reattach_seconds = 0.4
    with pytest.raises(DeviceCallFailed, match=DATABASE_UNAVAILABLE):
        provider.run("text")
    assert _state(settings, device) is state and len(device.runtime.jobs._jobs) == 1


def test_work_of_an_earlier_server_is_not_ended_by_an_outage_at_the_start(device: Device, settings: Settings) -> None:
    first = device_chat(settings, _work(device))
    answer = first.run("text")
    standing = _away_from(approved_for(settings, _work(device)), 1, 2)
    assert device_chat(settings, _work(device), standing=standing).run("text") == answer
    assert len(device.runtime.jobs._jobs) == 1


def test_a_cancellation_that_can_not_be_read_while_the_device_is_looked_for_is_asked_again(
        device: Device, settings: Settings) -> None:
    def unknown() -> bool:
        raise _error()

    provider = device_chat(settings, _work(device), cancelled=unknown,
                           standing=_away_from(approved_for(settings, _work(device)), 1, FOREVER))
    provider.reattach_seconds = 0.2
    with pytest.raises(DeviceCallFailed, match=DATABASE_UNAVAILABLE):
        provider.run("text")


def test_time_without_the_device_and_without_the_records_counts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[float] = []

    class Client:
        def __init__(self) -> None:
            self.sent = 0

        def execute(self, _request: dict[str, Any]) -> dict[str, Any]:
            self.sent += 1
            if self.sent == 1:
                raise NodeClientError("NODE_OFFLINE")
            return {"job_id": "job-1", "state": "SUCCEEDED"}

    class Watch(attachment._Unwatched):
        def cancel_requested(self) -> bool:
            started.append(started[0] if started else time.monotonic())
            if time.monotonic() - started[0] < 0.5:
                raise _error()
            return False

    monkeypatch.setattr(attachment, "checked_record", lambda record: record)
    client: Any = Client()
    job = attachment.JobAttachment(client, {"request_id": "r"}, timeout_seconds=5, poll_interval=0.01,
                                   reattach_seconds=60, watch=Watch())
    before, deadline = time.monotonic(), job._deadline
    job.follow()
    assert 0.5 <= job._waited <= time.monotonic() - before and job._deadline - deadline == pytest.approx(job._waited)


@pytest.mark.parametrize(("error", "away"), [
    (_error(), True), (_error("57P01"), True), (_error("08006"), True), (_error("53300"), True),
    (_error("57014"), False), (_error("55P03"), False), (_error("53100"), False), (_error("28P01"), False),
    (DataError("SELECT 1", {}, _Server("22P02")), False), (OSError("away"), False)])
def test_only_a_database_that_can_not_be_reached_is_away(error: Exception, away: bool) -> None:
    assert database_is_away(error) is away


@pytest.mark.parametrize(("error", "kind", "code"), [(_error(), RecordsAway, DATABASE_UNAVAILABLE),
                                                     (RecordsAway(), RecordsAway, DATABASE_UNAVAILABLE),
                                                     (_error("55P03"), NotAllowed, UNREADABLE)])
def test_every_caller_that_knows_only_refusals_is_refused(settings: Settings, error: Exception, kind: type[NotAllowed],
                                                          code: str) -> None:
    def standing() -> Standing:
        raise error

    with pytest.raises(NotAllowed) as refused:
        SendPermission(settings, PROJECT_A, DataClassification.INTERNAL, standing)._current()
    assert type(refused.value) is kind and refused.value.code == code


@pytest.mark.parametrize(("code", "raised"), [("KNOWLEDGE_UNAVAILABLE", RecordsAway), ("KNOWLEDGE_NOT_CONFIGURED", KnowledgeError)])
def test_the_database_of_the_documents_counts_too(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  code: str, raised: type[Exception]) -> None:
    class Scope:
        def __init__(self, given: object) -> None:
            self.given = given

        def __enter__(self) -> object:
            return self.given

        def __exit__(self, *_: object) -> None:
            return None

    def levels(*_: object, **__: object) -> dict[str, DataClassification]:
        raise KnowledgeError(code)

    monkeypatch.setattr("pados.db.session_scope", lambda *_: Scope(None))
    monkeypatch.setattr(device_jobs, "project_classification", lambda *_: DataClassification.INTERNAL)
    monkeypatch.setattr(device_jobs, "document_ids", lambda _: ["d"])
    monkeypatch.setattr(device_jobs, "knowledge_reader", lambda _: Scope(SimpleNamespace(levels=levels)))
    with pytest.raises(raised):
        device_jobs._level(settings, "00000000-0000-0000-0000-000000000001", tmp_path)


def test_a_cancellation_that_could_not_be_read_is_not_taken_as_read(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int] = []

    def scope(_settings: Settings) -> Any:
        asked.append(1)
        raise _error()

    monkeypatch.setattr("pados.db.session_scope", scope)
    cancelled = device_jobs._still_wanted(settings, "job")
    for _ in range(2):
        with pytest.raises(OperationalError):
            cancelled()
    assert len(asked) == 2
