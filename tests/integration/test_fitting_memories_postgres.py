# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Work gets the memories that fit it, not only the newest, and only confirmed ones of its own project (PostgreSQL)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.execution.semantic_context import CONTEXT_MEMORIES, resolve_database_semantic_context
from pados.memory import service
from pados.memory.packet import assemble_context_packet
from pados.memory.retrieval import RetrievalRequest
from pados.memory.task_query import fitting_memory_ids, task_query
from pados.work_management import run_memories
from pados.work_management.common import WorkRefused
from pados.worker.handoff import build_handoff
from tests.integration.test_memory_search_postgres import remember
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk  # noqa: F401


@pytest.fixture
def project(session: Session, tmp_path: Path) -> str:
    return _project(session, tmp_path / "ws")


class _Proof:
    def __init__(self, project: str) -> None:
        self.project, self.found = project, list[dict[str, Any]]()

    def execute(self, statement: Any, _values: Any) -> _Proof:
        scope = "context:scope" in str(statement)
        self.found = [{"project_id": self.project, "scope_version": 0}] if scope else []
        return self

    def mappings(self) -> _Proof:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self.found


def context_ids(session: Session, project: str, fitting: list[str]) -> list[str]:
    proof = _Proof(project)  # scope and accepted results come from the other database
    found = resolve_database_semantic_context(session, project, statement_factory=text, proof_session=proof, fitting_memories=fitting)
    return [item["id"] for item in found["promoted_memory"]["items"]]


@pytest.mark.parametrize(("title", "summary", "goal"), [
    ("Database backup", "The backup runs at ten in the evening.", "Please change the time of the database backup"),
    ("備份規則", "每天晚上十點備份資料庫。", "調整資料庫備份的時間")])
def test_an_old_memory_that_fits_comes_before_the_newest(session: Session, project: str, title: str, summary: str, goal: str) -> None:
    wanted = remember(session, project, title, summary)
    session.execute(text("SELECT pg_sleep(0.01)"))
    for number in range(CONTEXT_MEMORIES + 2):
        remember(session, project, f"Lunch menu {number}", f"Soup number {number}.")
    chosen = context_ids(session, project, fitting_memory_ids(session, project, goal, CONTEXT_MEMORIES))
    assert chosen[0] == wanted and len(chosen) == CONTEXT_MEMORIES


def test_only_confirmed_current_memories_of_the_project_count(session: Session, project: str, tmp_path: Path) -> None:
    other = _project(session, tmp_path / "other")
    foreign = remember(session, other, "Backup", "Backup of another project.")
    candidate = remember(session, project, "Backup", "An unconfirmed backup rule.", confirm=False)
    good = remember(session, project, "Backup", "The backup rule.")
    assert fitting_memory_ids(session, project, "backup", 12) == [good]
    # Even a list that names the others does not bring them in.
    assert context_ids(session, project, [foreign, candidate]) == [good]
    service.mark_memory_stale(session, memory_id=good)
    assert fitting_memory_ids(session, project, "backup", 12) == [] and context_ids(session, project, [good]) == []


def test_a_step_finds_memories_by_its_description_and_the_worker_gets_procedures(session: Session, project: str) -> None:
    remember(session, project, "Printing", "Toner is in the cupboard on floor three.", memory_type="procedural")
    query = task_query("Step two", "Explain with short words where the toner of the printer lies")
    packet = assemble_context_packet(session, request=RetrievalRequest(project_id=project, query=query, purpose="worker-job", max_tokens=2400),
                                     request_id="r")
    handoff = build_handoff(job_id="j", project_id=project, request={}, context_packet=packet, allowed_actions=[], prohibited_actions=[],
                            allowed_paths=[], validation_commands=[])
    assert [item["title"] for item in handoff.relevant_facts] == ["Printing"]


def test_a_run_shows_the_memories_its_model_was_given(desk: Desk) -> None:
    memory = remember(desk.session, desk.project_id, "Link rule", "Links are relative.")
    event = desk.session.execute(text("SELECT id::text FROM memory_authority_events WHERE memory_id = CAST(:m AS uuid) ORDER BY version DESC LIMIT 1"),
                                 {"m": memory}).scalar_one()
    desk.confirm()
    desk.add("Check links")
    plan = desk.submit()
    desk.approve(plan)
    loop = desk.start(plan)
    assert run_memories.of_run(desk.session, loop) == {"project_id": desk.project_id, "used": [], "offered": None}
    job = desk.session.execute(text("""
        INSERT INTO worker_jobs(request_id, project_id, worker_id, worker_type, status, capability_id, working_directory, isolation_type,
                                attempt_number, timeout_seconds, routing_explanation, idempotency_key, route_payload, usage_metadata, approval_id)
        SELECT request_id, project_id, 'w', 'OLLAMA', 'SUCCEEDED', 'SUMMARIZE', '.', 'READ_ONLY', 1, 60, '', gen_random_uuid()::text,
               '{}'::jsonb, CAST(:usage AS jsonb), approval_id FROM task_loops WHERE id = CAST(:l AS uuid) RETURNING id::text"""),
        {"l": loop, "usage": json.dumps({"memories_used": [{"title": "Link rule", "authority_event_id": event}]})}).scalar_one()
    desk.session.execute(text("""
        INSERT INTO task_loop_iterations(loop_id, iteration_number, plan_id, step_id, status, job_id, idempotency_key)
        SELECT l.id, 1, l.active_plan_id, s.id, 'RUNNING', CAST(:j AS uuid), 'k' FROM task_loops l
        JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id WHERE l.id = CAST(:l AS uuid) LIMIT 1"""), {"l": loop, "j": job})
    assert run_memories.of_run(desk.session, loop)["used"] == [
        {"step": "Check links", "iteration": 1, "search": None,
         "memories": [{"title": "Link rule", "memory_id": memory, "by": "WORDS"}]}]
    with pytest.raises(WorkRefused, match="LOOP_NOT_FOUND"):
        run_memories.of_run(desk.session, "00000000-0000-4000-8000-000000000000")
