# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D4 fixture helpers are imported by name
"""Runs that a person started go on in the server: the step driver, and the cancel that ends running work.

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database at the operational head).
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text

from pados.control import service as control_service
from pados.loop import service as loop_service
from pados.memory_desk.indexer import MemoryIndexer
from pados.memory_desk.work import WorkMemories
from pados.step_driver import driver as driver_module
from pados.step_driver.driver import StepDriver
from pados.step_driver.run_watch import cancel_run, step_loop
from pados.work_management import run_memories
from pados.worker import command as command_module
from pados.worker import service as worker_service
from tests.integration.test_memory_desk_postgres import Related
from tests.integration.test_memory_search_postgres import remember
from tests.integration.test_rc2_loop_model_handoff_postgres import _install_router, _seed_loop
from tests.integration.test_sec9_model_call_outside_transaction_postgres import _scope, engine  # noqa: F401

REAL_COMMAND = command_module.run_registered_command
QUICK = 0.05


class Model:
    """A local model that answers at once, or only after ``release`` is set."""

    def __init__(self, blocked: bool = False) -> None:
        self.release, self.asked, self.calls, self.hung_up = threading.Event(), threading.Event(), 0, False
        if not blocked:
            self.release.set()

    async def chat(self, _prompt: str, *, response_schema: Any = None) -> str:
        del response_schema
        self.calls += 1
        self.asked.set()
        try:
            while not self.release.is_set():
                await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            self.hung_up = True
            raise
        return "a short draft"


class Bench:
    """One started loop (a command, then a model step) and the servers that may drive it."""

    def __init__(self, engine: Engine, root: Path, patch: pytest.MonkeyPatch) -> None:
        self.engine, self.root, self.patch, self.scope = engine, root, patch, _scope(engine)
        self.drivers: list[StepDriver] = []
        self.model = Model()
        patch.setattr(worker_service, "build_chat_provider", lambda *_a, **_k: self.model)
        patch.setattr(driver_module, "WAIT_FOR_JOB_SECONDS", QUICK)
        patch.setattr(driver_module, "RETRY_FIRST", QUICK)
        self.settings = SimpleNamespace(local_inference_timeout_seconds=20, artifact_root=str(root / "artifacts"),
                                        step_driver_enabled=True, step_driver_workers=2)
        with self.scope() as session:
            self.ids = _seed_loop(session, root / "ws")
        self.loop_id = self.ids["loop_id"]
        self.started_by("control-api")

    def started_by(self, owner: str) -> None:
        with self.scope() as session:
            loop_service._event(session, self.loop_id, self.ids["project_id"], "LOOP_STARTED", {"owner": owner})
            session.execute(text("UPDATE task_loop_leases SET owner_instance = :o WHERE loop_id = CAST(:l AS uuid)"),
                            {"o": owner, "l": self.loop_id})

    def server(self) -> StepDriver:
        made = StepDriver(self.settings, self.scope, scan_seconds=QUICK,
                          engine_factory=lambda _s: create_engine(self.engine.url))
        self.drivers.append(made)
        made.start()
        return made

    def one(self, statement: str) -> Any:
        with self.engine.connect() as connection:
            return connection.execute(text(statement), {"l": self.loop_id}).scalar_one()

    def status(self) -> str:
        return str(self.one("SELECT status FROM task_loops WHERE id = CAST(:l AS uuid)"))

    def iterations(self) -> int:
        return int(self.one("SELECT count(*) FROM task_loop_iterations WHERE loop_id = CAST(:l AS uuid)"))

    def slow_command(self) -> Path:
        """The first step's command says that it runs and then sleeps for a minute."""
        marker = self.root / "running"
        program = f"import pathlib,time; pathlib.Path({str(marker)!r}).touch(); time.sleep(60)"
        spec = replace(command_module.COMMANDS["python_version"], arguments=["-c", program])
        self.patch.setitem(command_module.COMMANDS, "python_version", spec)
        self.patch.setattr(worker_service, "run_registered_command", REAL_COMMAND)
        return marker


def until(done: Callable[[], bool], seconds: float = 20.0) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.03)


@pytest.fixture
def bench(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bench]:
    _install_router(monkeypatch)
    made = Bench(engine, tmp_path, monkeypatch)
    yield made
    made.model.release.set()
    for one in made.drivers:
        one.stop()
    if made.status() not in {"COMPLETED", "CANCELLED"}:
        with made.scope() as session:
            loop_service.cancel_loop(session, made.loop_id)


def test_a_started_run_finishes_without_a_page(bench: Bench) -> None:
    server = bench.server()
    until(lambda: bench.status() == "COMPLETED")
    assert (bench.iterations(), bench.model.calls, server.state()) == (2, 1, "WORKING")
    until(lambda: server.view()["loops"] == [])


def test_a_step_is_given_the_memory_that_means_the_same_and_the_run_says_so(bench: Bench) -> None:
    project = bench.ids["project_id"]
    with bench.scope() as session:
        title = str(session.execute(text(
            "SELECT s.title FROM task_plan_steps s JOIN task_loops l ON l.active_plan_id = s.task_plan_id "
            "WHERE l.id = CAST(:l AS uuid) ORDER BY s.sequence DESC LIMIT 1"), {"l": bench.loop_id}).scalar_one())
        memory = remember(session, project, "Kumquat", "Peel it.")

    class Alike(Related):
        """The title of the model step means the same as the memory. They share no word."""

        groups = ((title.lower(), "kumquat"),)

    model = Alike()
    assert MemoryIndexer(bench.scope, model).look_once() is None
    memories = WorkMemories(bench.scope, lambda: model)
    server = StepDriver(bench.settings, bench.scope, step=memories.step, scan_seconds=QUICK,
                        engine_factory=lambda _s: create_engine(bench.engine.url))
    bench.drivers.append(server)
    server.start()
    until(lambda: bench.status() == "COMPLETED")
    with bench.scope() as session:
        (used,) = run_memories.of_run(session, bench.loop_id)["used"]
    assert used["search"] == {"mode": "HYBRID", "reason": None}
    assert used["memories"] == [{"title": "Kumquat", "memory_id": memory, "by": "MEANING"}]


def test_two_servers_never_step_the_same_run_twice(bench: Bench) -> None:
    bench.model = Model(blocked=True)
    first, second = bench.server(), bench.server()
    bench.model.asked.wait(20)
    until(lambda: "OTHER_PROCESS" in {item["state"] for one in (first, second) for item in one.view()["loops"]})
    bench.model.release.set()
    until(lambda: bench.status() == "COMPLETED")
    assert (bench.iterations(), bench.model.calls) == (2, 1)


def test_the_page_and_the_driver_together_still_run_each_step_once(bench: Bench) -> None:
    bench.server()

    def page() -> None:
        for number in range(6):
            try:
                step_loop(bench.settings, loop_id=bench.loop_id, artifact_root=bench.root / "artifacts",
                          idempotency_key=f"page-{number}", session_factory=bench.scope, engine=bench.engine)
            except (ValueError, PermissionError):
                pass

    pages = [threading.Thread(target=page) for _ in range(3)]
    for thread in pages:
        thread.start()
    for thread in pages:
        thread.join()
    until(lambda: bench.status() == "COMPLETED")
    assert (bench.iterations(), bench.model.calls) == (2, 1)


@pytest.mark.parametrize("status", ["PAUSED", "WAITING_HUMAN", "BLOCKED", "READY"])
def test_only_a_running_loop_is_driven(bench: Bench, status: str) -> None:
    with bench.engine.begin() as connection:
        connection.execute(text("UPDATE task_loops SET status = :s WHERE id = CAST(:l AS uuid)"),
                           {"s": status, "l": bench.loop_id})
    server = bench.server()
    until(lambda: server._scanned is not None)
    time.sleep(0.4)
    assert (bench.status(), bench.iterations(), server.view()["loops"]) == (status, 0, [])


def test_a_run_from_a_terminal_belongs_to_the_terminal(bench: Bench) -> None:
    bench.started_by("pados-cli")
    server = bench.server()
    until(lambda: server._scanned is not None)
    time.sleep(0.4)
    assert bench.iterations() == 0
    with bench.scope() as session:
        assert server.about(session, bench.loop_id)["drives"] is False


def test_a_named_worker_that_holds_the_lease_is_respected(bench: Bench) -> None:
    with bench.engine.begin() as connection:
        connection.execute(text("UPDATE task_loop_leases SET owner_instance = 'worker-7', lease_expires_at = now() "
                                "+ interval '5 minutes' WHERE loop_id = CAST(:l AS uuid)"), {"l": bench.loop_id})
    server = bench.server()
    until(lambda: [item["code"] for item in server.view()["loops"]] == ["LOOP_LEASE_HELD"])
    assert bench.iterations() == 0
    until(lambda: server.view()["loops"][0]["state"] == "STALLED")
    assert server.health().reason == "STEP_DRIVER_RUN_STALLED"


def test_a_revoked_approval_stops_the_run_and_waits_for_a_person(bench: Bench) -> None:
    with bench.scope() as session:
        approval = session.execute(text("SELECT a.id::text, a.version FROM control_approvals a JOIN task_loops l "
                                        "ON l.approval_id = a.id WHERE l.id = CAST(:l AS uuid)"),
                                   {"l": bench.loop_id}).one()
        control_service.revoke_approval(session, approval[0], version=approval[1], reason="changed my mind",
                                        idempotency_key=f"revoke-{bench.loop_id}")
    bench.server()
    until(lambda: bench.status() == "WAITING_HUMAN")
    assert (bench.iterations(), bench.model.calls) == (0, 0)


def test_a_server_that_stops_during_a_model_call_leaves_the_job_for_the_next_one(bench: Bench) -> None:
    bench.model = first = Model(blocked=True)
    server = bench.server()
    assert first.asked.wait(20)
    began = time.monotonic()
    server.stop()
    assert time.monotonic() - began < 5 and first.hung_up and server.state() == "STOPPED"
    assert bench.status() == "RUNNING"
    assert bench.one("SELECT j.status FROM worker_jobs j JOIN task_loop_iterations i ON i.job_id = j.id WHERE "
                     "i.loop_id = CAST(:l AS uuid) ORDER BY i.iteration_number DESC LIMIT 1") == "ROUTED"
    bench.model = Model()
    bench.server()
    until(lambda: bench.status() == "COMPLETED")
    assert (bench.iterations(), bench.model.calls) == (2, 1)


def test_a_server_that_stops_during_a_command_runs_it_again_later(bench: Bench) -> None:
    marker = bench.slow_command()
    server = bench.server()
    until(marker.exists)
    began = time.monotonic()
    server.stop()
    assert time.monotonic() - began < 5 and (bench.status(), bench.iterations()) == ("RUNNING", 0)


def test_cancel_ends_a_running_command_at_once(bench: Bench) -> None:
    marker = bench.slow_command()
    server = bench.server()
    until(marker.exists)
    began = time.monotonic()
    row = cancel_run(bench.settings, bench.loop_id, session_factory=bench.scope, engine=bench.engine)
    assert row["status"] == "CANCELLED" and time.monotonic() - began < 5
    until(lambda: server.view()["loops"] == [])
    assert bench.status() == "CANCELLED"


def test_cancel_hangs_up_a_running_model_call(bench: Bench) -> None:
    bench.model = Model(blocked=True)
    server = bench.server()
    assert bench.model.asked.wait(20)
    cancel_run(bench.settings, bench.loop_id, session_factory=bench.scope, engine=bench.engine)
    until(lambda: bench.model.hung_up, 5)
    until(lambda: server.view()["loops"] == [])
    assert bench.status() == "CANCELLED"
    assert bench.one("SELECT j.status FROM worker_jobs j JOIN task_loop_iterations i ON i.job_id = j.id WHERE "
                     "i.loop_id = CAST(:l AS uuid) ORDER BY i.iteration_number DESC LIMIT 1") == "CANCELLED"


def test_a_refused_cancel_leaves_no_signal_behind(bench: Bench) -> None:
    bench.server()
    until(lambda: bench.status() == "COMPLETED")
    with pytest.raises(ValueError, match="LOOP_TRANSITION_REFUSED"):
        cancel_run(bench.settings, bench.loop_id, session_factory=bench.scope, engine=bench.engine)
    held = ("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND CAST(:l AS text) IS NOT NULL "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())")
    until(lambda: bench.one(held) == 0)  # the driver lets go of its own lock just after COMPLETED
