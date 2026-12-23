# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the live product loop fixture is imported by name and requested as a test parameter
"""An accepted result proposes a CANDIDATE memory with its evidence, on both PostgreSQL lanes."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError
from pados.loop import acceptance
from pados.memory.freshness import SourceState, check_source
from pados.memory_desk import accepted_results
from pados.work_management import run_memories
from tests.integration.test_final_convergence_product_loop_postgres import (
    Live,
    _decide,
    _run_task,
    _scope,
    _step_up,
    _submit,
    live,
    pytestmark,
)

__all__ = ["live", "pytestmark"]


def _finish(live: Live, monkeypatch: pytest.MonkeyPatch, action: str = "approve") -> tuple[str, str]:
    task = _run_task(live, monkeypatch)
    submitted = _submit(live, task["loop_id"])
    candidate, approval = str(submitted["candidate_id"]), str(submitted["approval_id"])
    waiting = live.client.get("/remote/v1/attention", headers=live.headers).json()["waiting_approval"]
    assert [row["approval_ref"] for row in waiting] == [approval]
    headers, proof = _step_up(live, approval, action.upper())
    answer = _decide(live, headers, approval, candidate, proof, action)
    assert answer.status_code == 200, answer.text
    return candidate, str(task["loop_id"])


def _memories(live: Live) -> list[dict[str, Any]]:
    with Session(live.op_engine) as session:
        return [dict(row) for row in session.execute(text("""
            SELECT m.*, e.authority_state, e.version, e.origin_type, e.result_ref, e.evidence_ref, e.evidence_status
            FROM memory_records m JOIN memory_authority_events e ON e.memory_id = m.id
            WHERE m.project_id = CAST(:p AS uuid) AND m.source_type = 'accepted_result'"""),
            {"p": live.project_id}).mappings()]


def _open(live: Live) -> list[str]:
    with Session(live.op_engine) as session:
        return [row["candidate_id"] for row in accepted_results.accepted_without_memory(session, live.project_id)]


def test_an_accepted_result_proposes_one_unverified_memory(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, loop = _finish(live, monkeypatch)
    memory, = _memories(live)
    assert (memory["authority_state"], memory["version"]) == ("CANDIDATE", 1)
    assert memory["verification_status"] == "UNVERIFIED" and memory["origin_type"] == "SYSTEM"
    assert memory["source_uri"] == f"result-candidate:{candidate}" and memory["evidence_status"] == "PROVIDED"
    assert memory["evidence_ref"] == f"task-loop:{loop}" and memory["result_ref"].startswith("result-receipt:")
    assert "Final convergence task" in memory["title"] and "Read source notes: complete" in memory["content_summary"]
    assert "Execution receipts (3)" in memory["content_summary"] and _open(live) == []
    with Session(live.op_engine) as session:
        assert check_source(session, project_id=live.project_id, source_uri=memory["source_uri"],
                            source_hash=memory["source_hash"]) is SourceState.UNCHANGED
        shown = run_memories.of_run(session, loop)
        assert run_memories.of_run(session, loop)["used"] == []  # a run without a model step was given none
    assert shown["project_id"] == live.project_id and shown["offered"] is not None
    assert (shown["offered"]["memory_id"], shown["offered"]["authority_state"]) == (str(memory["id"]), "CANDIDATE")
    assert shown["offered"]["evidence_ref"] == f"task-loop:{loop}"
    # The same acceptance again, and a second proposal, add nothing.
    again = asyncio.run(live.ports.commit()(
        scope_id=live.project_id, expected_version=0, candidate_ref=candidate, manifest_hash="", approval_ref="",
        actor="owner", binding=type("Binding", (), {"kind": "RESULT_CANDIDATE"})()))
    assert again["status"] == "COMMITTED" and len(_memories(live)) == 1


def test_a_failed_proposal_leaves_the_acceptance_and_can_be_repeated(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> str:
        raise RuntimeError("memory store down")

    with monkeypatch.context() as patched:
        patched.setattr(accepted_results.service, "add_memory_record", broken)
        candidate, _loop = _finish(live, monkeypatch)
    assert _scope(live) == 1 and _memories(live) == []  # accepted and committed, no memory
    assert _open(live) == [candidate]  # and that is visible
    for _ in range(2):
        with Session(live.op_engine) as session, session.begin():
            accepted_results.propose_again(session, live.settings, live.project_id, candidate)
    assert len(_memories(live)) == 1 and _open(live) == []


def test_only_a_committed_acceptance_is_remembered(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, _loop = _finish(live, monkeypatch, "reject")
    assert _memories(live) == [] and _open(live) == []
    with Session(live.op_engine) as session, pytest.raises(ProductControlError) as refused:
        accepted_results.propose_again(session, live.settings, live.project_id, candidate)
    assert refused.value.code == "RESULT_NOT_COMMITTED"
    with Session(live.op_engine) as session, pytest.raises(ProductControlError) as foreign:
        accepted_results.propose_again(session, live.settings, "00000000-0000-0000-0000-000000000000", candidate)
    assert foreign.value.code == "RESULT_NOT_FOUND"
    assert accepted_results.after_acceptance(live.op_engine, candidate, {"status": "STALE"}) is None
    assert acceptance.acceptance_operation_id(candidate)
