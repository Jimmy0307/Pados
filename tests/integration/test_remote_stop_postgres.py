# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the fixtures are imported by name and requested as test parameters
"""A cancel from the phone stops what the run is doing now: a real command and a model call, driven by the step driver.

Runs on the operational database of the proof lane (PADOS_TEST_OPERATIONAL_DATABASE, loopback).
"""
from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from pados.config import get_settings, lane_settings
from pados.loop import service as loop_service
from pados.remote import live_tasks
from pados.remote.jobs import ControlAction, RemoteJobController
from pados.remote.loop_control import LOOP_PREFIX, LoopControlBackend, loop_id_of
from pados.step_driver import run_watch
from pados.step_driver.slots import Slots
from pados.state_proof.service import build_proof_engine
from tests.integration.test_final_convergence_product_loop_postgres import OPERATIONAL
from tests.integration.test_step_driver_postgres import Bench, Model, bench, until  # noqa: F401

pytestmark = pytest.mark.skipif(not OPERATIONAL, reason="DATABASE_INTEGRATION_SUITE: set PADOS_TEST_OPERATIONAL_DATABASE")


@pytest.fixture
def engine() -> Iterator[Engine]:
    settings = get_settings()
    if settings.db_host not in {"127.0.0.1", "localhost"}:
        pytest.fail("this test needs a loopback database")
    built = build_proof_engine(lane_settings(settings, OPERATIONAL).database_url)
    yield built
    built.dispose()


def _controller(bench: Bench) -> RemoteJobController:
    def summary(run_id: str) -> dict[str, Any] | None:
        with Session(bench.engine) as session:
            return live_tasks.run(session, loop_id_of(run_id) or "")

    return RemoteJobController(LoopControlBackend(bench.engine, summary))


def _cancel(bench: Bench) -> tuple[str, float]:
    began = time.monotonic()
    record = _controller(bench).control(run_id=f"{LOOP_PREFIX}{bench.loop_id}", action=ControlAction.CANCEL, actor_id="owner")
    return str(record.state), time.monotonic() - began


def test_a_running_command_is_ended_by_the_phone(bench: Bench) -> None:
    marker = bench.slow_command()  # a real process that would sleep for a minute
    server = bench.server()
    until(marker.exists)
    state, seconds = _cancel(bench)
    assert state == "CANCEL_COMPLETED" and seconds < 5
    until(lambda: server.view()["loops"] == [])
    assert bench.status() == "CANCELLED"


def test_a_running_model_call_is_hung_up_by_the_phone(bench: Bench) -> None:
    bench.model = Model(blocked=True)
    server = bench.server()
    assert bench.model.asked.wait(20)
    assert _cancel(bench)[0] == "CANCEL_COMPLETED"
    until(lambda: bench.model.hung_up, 5)
    until(lambda: server.view()["loops"] == [])


@pytest.mark.parametrize(("action", "event"), [(ControlAction.PAUSE, "LOOP_PAUSED"), (ControlAction.CANCEL, "LOOP_CANCELLED")])
def test_the_event_of_the_run_names_who_asked(bench: Bench, action: ControlAction, event: str) -> None:
    _controller(bench).control(run_id=f"{LOOP_PREFIX}{bench.loop_id}", action=action, actor_id="owner")
    assert bench.one("SELECT payload_json->>'actor' FROM task_loop_events WHERE loop_id = CAST(:l AS uuid) AND "
                     f"event_type = '{event}'") == "REMOTE:owner"


def test_the_home_computer_too_waits_with_one_cancel_for_a_run_and_a_waiting_pause_is_not_in_its_way(bench: Bench) -> None:
    def ask(action: Callable[..., Any]) -> Any:
        try:
            return action(None, bench.loop_id, session_factory=lambda _s: bench.scope(), engine=bench.engine)["status"]
        except ValueError as exc:
            return str(exc)

    with ThreadPoolExecutor(8) as pool:
        with bench.scope() as holder:
            loop_service.get_loop_for_update(holder, bench.loop_id)
            waiting = [pool.submit(ask, run_watch.pause_run), pool.submit(ask, run_watch.cancel_run)]
            time.sleep(1)
            again = [pool.submit(ask, run_watch.pause_run), pool.submit(ask, run_watch.cancel_run)]
            assert {one.result(2) for one in again} == {"LOOP_CONTROL_IN_PROGRESS"}
            assert not any(one.done() for one in waiting)
        assert waiting[1].result(10) == "CANCELLED"
    assert bench.status() == "CANCELLED"


def test_a_cancel_from_the_phone_never_takes_the_place_of_one_at_home(bench: Bench) -> None:
    with ThreadPoolExecutor(2) as pool:
        with bench.scope() as holder:
            loop_service.get_loop_for_update(holder, bench.loop_id)
            phone = pool.submit(_cancel, bench)
            time.sleep(1)
            home = pool.submit(run_watch.cancel_run, None, bench.loop_id, session_factory=lambda _s: bench.scope(),
                               engine=bench.engine)
            time.sleep(0.5)
            assert not phone.done() and not home.done()
        phone.result(20)
        with contextlib.suppress(ValueError):  # the other one was first
            home.result(20)
    assert bench.status() == "CANCELLED"


def _resume(bench: Bench, loop_id: str) -> str:
    try:
        return str(run_watch.resume_run(None, loop_id, session_factory=lambda _s: bench.scope(), engine=bench.engine)["status"])
    except ValueError as exc:
        return str(exc)


def test_only_one_resume_waits_for_a_run_and_the_next_is_refused_at_once(bench: Bench) -> None:
    run_watch.pause_run(None, bench.loop_id, session_factory=lambda _s: bench.scope())
    with ThreadPoolExecutor(2) as pool:
        with bench.scope() as holder:
            loop_service.get_loop_for_update(holder, bench.loop_id)
            waiting = pool.submit(_resume, bench, bench.loop_id)
            time.sleep(1)
            assert pool.submit(_resume, bench, bench.loop_id.upper()).result(2) == "LOOP_CONTROL_IN_PROGRESS"
            assert not waiting.done()
        assert waiting.result(10) == "RUNNING"
    assert "LOOP_CONTROL_IN_PROGRESS" not in _resume(bench, bench.loop_id)  # the place is free again


def test_a_resume_without_a_free_place_is_refused_and_changes_nothing(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    run_watch.pause_run(None, bench.loop_id, session_factory=lambda _s: bench.scope())
    places = Slots(2)
    monkeypatch.setattr(run_watch, "_HOME_RESUMES", places)
    with places.one("a"), places.one("b"):
        assert _resume(bench, bench.loop_id) == "LOOP_CONTROL_IN_PROGRESS"
        assert bench.status() == "PAUSED"
    assert _resume(bench, bench.loop_id) == "RUNNING"
