# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D4 fixture helpers are imported by name
"""A TaskLoop keeps going: a retried or resumed step runs again, a long model call keeps its lease, and the
execution budget ends a loop.

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database at the operational head).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from pados.control import service as control_service
from pados.loop import continuity
from pados.loop import service as loop_service
from pados.worker import service as worker_service
from tests.integration.test_op004_lease_model_takeover_postgres import _take_over
from tests.integration.test_rc2_loop_model_handoff_postgres import _install_router, _seed_loop
from tests.integration.test_sec9_model_call_outside_transaction_postgres import (  # noqa: F401 - fixture by name
    SETTINGS,
    LockProbe,
    _scope,
    _seed,
    engine,
)


def _step(runtime: dict[str, str], scope: Any, root: Path) -> dict[str, Any]:
    return loop_service.run_step(SETTINGS, loop_id=runtime["loop_id"], artifact_root=root / "artifacts",
                                 idempotency_key=f"cont-{uuid4()}", session_factory=scope)


def _fresh_loop(engine: Engine, root: Path, monkeypatch: pytest.MonkeyPatch, policy: str,
                outcomes: list[str]) -> tuple[dict[str, str], Any]:
    """A started loop whose first step's command ends with ``outcomes`` in turn, then really runs."""
    _install_router(monkeypatch)
    real, pending = worker_service.run_registered_command, iter(outcomes)

    def run(*args: Any, **kwargs: Any) -> Any:
        outcome = next(pending, None)
        if outcome is None:
            return real(*args, **kwargs)
        return {"stdout": "", "stderr": "", "status": outcome, "exit_code": 1, "error_code": "SYNTHETIC"}

    monkeypatch.setattr(worker_service, "run_registered_command", run)
    scope = _scope(engine)
    with scope() as session:
        runtime = _seed_loop(session, root / "ws")
        session.execute(text("UPDATE task_plan_steps SET failure_policy = :p WHERE task_plan_id = "
                             "(SELECT active_plan_id FROM task_loops WHERE id = CAST(:l AS uuid)) AND sequence = 1"),
                        {"p": policy, "l": runtime["loop_id"]})
    return runtime, scope


def test_a_transient_failure_is_retried_on_the_same_step(engine: Engine, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, scope = _fresh_loop(engine, tmp_path, monkeypatch, "retry_transient", ["FAILED"])
    assert _step(runtime, scope, tmp_path)["decision"] == "RETRY_SAME_STEP"
    second = _step(runtime, scope, tmp_path)  # before the fix: "no ready step", the loop was BLOCKED for good
    assert (second["decision"], second["job"]["status"]) == ("ADVANCE_STEP", "SUCCEEDED")


def test_retries_stay_bounded_by_the_attempt_limit(engine: Engine, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, scope = _fresh_loop(engine, tmp_path, monkeypatch, "retry_transient", ["FAILED"] * 20)
    decisions = []
    for _ in range(10):
        result = _step(runtime, scope, tmp_path)
        decisions.append(result["decision"])
        if result["status"] != "RUNNING":
            break
    assert decisions[-1] != "RETRY_SAME_STEP" and len(decisions) < 10


@pytest.mark.parametrize("stopped", ["PAUSED", "WAITING_HUMAN", "FAILED_RECOVERABLE"])
def test_a_person_can_resume_a_stopped_loop_and_the_failed_step_runs_again(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stopped: str) -> None:
    runtime, scope = _fresh_loop(engine, tmp_path, monkeypatch, "fail_recoverable", ["FAILED"])
    assert _step(runtime, scope, tmp_path)["status"] == "PAUSED"  # negative progress
    with engine.begin() as connection:
        connection.execute(text("UPDATE task_loops SET status = :s WHERE id = CAST(:l AS uuid)"),
                           {"s": stopped, "l": runtime["loop_id"]})
    with pytest.raises(ValueError, match="LOOP_NOT_RUNNING"):
        _step(runtime, scope, tmp_path)  # it never continues by itself
    with scope() as session:
        assert loop_service.resume_loop(session, runtime["loop_id"])["status"] == "RUNNING"
    assert _step(runtime, scope, tmp_path)["decision"] == "ADVANCE_STEP"


def test_resuming_never_skips_the_approval_check(engine: Engine, tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, scope = _fresh_loop(engine, tmp_path, monkeypatch, "fail_recoverable", ["FAILED"])
    _step(runtime, scope, tmp_path)
    with scope() as session:
        loop_service.resume_loop(session, runtime["loop_id"])
        approval = session.execute(text("SELECT a.id::text, a.version FROM control_approvals a JOIN task_loops l "
                                        "ON l.approval_id = a.id WHERE l.id = CAST(:l AS uuid)"),
                                   {"l": runtime["loop_id"]}).one()
        control_service.revoke_approval(session, approval[0], version=approval[1], reason="withdrawn while stopped",
                                        idempotency_key=f"cont-revoke-{uuid4()}")
    assert _step(runtime, scope, tmp_path)["status"] == "WAITING_HUMAN"


def test_the_execution_budget_ends_the_loop_before_another_step(engine: Engine, tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, scope = _seed(engine, tmp_path, monkeypatch)
    with engine.begin() as connection:
        connection.execute(text("UPDATE task_loop_iterations SET started_at = completed_at - interval '2 days' "
                                "WHERE loop_id = CAST(:l AS uuid)"), {"l": runtime["loop_id"]})
    probe = LockProbe(engine, {})
    monkeypatch.setattr(worker_service, "build_chat_provider", lambda *_a, **_k: probe)
    ended = _step(runtime, scope, tmp_path)
    assert (ended["status"], probe.calls) == ("TIMED_OUT", 0)


def _expiring(loop_id: str, seen: dict[str, Any]) -> Any:
    def during(connection: Any) -> None:
        connection.execute(text("UPDATE task_loop_leases SET lease_expires_at = now() + interval '1 second' "
                                "WHERE loop_id = CAST(:l AS uuid)"), {"l": loop_id})
        connection.commit()
        time.sleep(1.5)  # longer than what is left of the lease
        seen["live"] = connection.execute(text("SELECT lease_expires_at > now() + interval '4 minutes' "
                                               "FROM task_loop_leases WHERE loop_id = CAST(:l AS uuid)"),
                                          {"l": loop_id}).scalar_one()
    return during


def test_a_call_longer_than_the_lease_keeps_it(engine: Engine, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, scope = _seed(engine, tmp_path, monkeypatch)
    monkeypatch.setattr(continuity, "LEASE_RENEWAL_SECONDS", 0.2)
    seen: dict[str, Any] = {}
    with engine.connect() as connection:
        probe = LockProbe(engine, {}, during_call=None)
        probe.during_call = lambda _c: _expiring(runtime["loop_id"], seen)(connection)
        monkeypatch.setattr(worker_service, "build_chat_provider", lambda *_a, **_k: probe)
        result = _step(runtime, scope, tmp_path)
    assert seen["live"] is True and result["loop"]["status"] == "COMPLETED"


def test_a_heartbeat_never_takes_back_a_lost_lease(engine: Engine, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, scope = _seed(engine, tmp_path, monkeypatch)
    with engine.begin() as connection:
        _take_over(runtime["loop_id"])(connection)
    with continuity.lease_heartbeat(scope, SETTINGS, loop_id=runtime["loop_id"], owner="worker-a",
                                    interval_seconds=0.05):
        time.sleep(0.4)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT owner_instance FROM task_loop_leases WHERE loop_id = "
                                       "CAST(:l AS uuid)"), {"l": runtime["loop_id"]}).scalar_one() == "worker-b"
