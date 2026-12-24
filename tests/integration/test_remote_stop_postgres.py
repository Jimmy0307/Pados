# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the fixtures are imported by name and requested as test parameters
"""A cancel from the phone stops what the run is doing now: a real command and a model call, driven by the step driver.

Runs on the operational database of the proof lane (PADOS_TEST_OPERATIONAL_DATABASE, loopback).
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from pados.config import get_settings, lane_settings
from pados.remote import live_tasks
from pados.remote.jobs import ControlAction, RemoteJobController
from pados.remote.loop_control import LOOP_PREFIX, LoopControlBackend, loop_id_of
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
