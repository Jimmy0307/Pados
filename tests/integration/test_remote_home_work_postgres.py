# SPDX-License-Identifier: AGPL-3.0-only
"""A task from the phone at the home computer: a draft that runs nothing, its later progress, pause and cancel.

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database at the operational head).
"""
from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from pados.config import Settings
from pados.control import service as control_service
from pados.remote.home_work import LOOP_PREFIX, LoopControlBackend, LoopRuns, draft_goal, task_progress
from pados.remote.intent import RemoteIntentEnvelope, parse_client_intent
from pados.remote.jobs import ControlAction, ExecutionBackend, RemoteJobController
from pados.remote.live import LiveRemotePorts
from pados.work_management import goals
from tests.integration.device_live_support import approved_run
from tests.integration.test_rc2_approval_binding_postgres import _project

WORDS = "Summarize the maintenance notes\nand tell me what is missing"


def _approval(session: Session, project_id: str) -> str:
    return str(control_service.create_approval(session, {"project_id": project_id, "proposal_summary": "remote test",
                                                         "proposal_hash": "0" * 64, "idempotency_key": str(uuid4())})["id"])


class NoOthers:
    supports_pause = False
    supports_cancel = False

    def exists(self, run_id: str) -> bool:
        return run_id == "product-run"

    def is_terminal(self, run_id: str) -> bool:
        return False

    def pause(self, run_id: str) -> bool:
        raise AssertionError("not supported")

    resume = request_cancel = pause


@dataclass
class Home:
    engine: Engine
    ports: LiveRemotePorts
    project_id: str

    def intent(self, words: str = WORDS, intent_id: str | None = None) -> RemoteIntentEnvelope:
        return parse_client_intent({"intent_id": intent_id or f"i-{uuid4()}", "project_id": self.project_id,
                                    "intent_type": "START_TASK", "human_message": words},
                                   actor_id="owner", session_id="rs-1")

    def send(self, envelope: RemoteIntentEnvelope) -> str:
        context = SimpleNamespace(context_fingerprint="f" * 64, context=SimpleNamespace(scope_version=0))
        return asyncio.run(self.ports.submit_task(envelope, cast(Any, context)))

    def rows(self, statement: str, **values: Any) -> list[dict[str, Any]]:
        with Session(self.engine) as session, session.begin():
            result = session.execute(text(statement), {"p": self.project_id, **values})
            return [dict(row) for row in result.mappings()] if result.returns_rows else []

    def loop(self, status: str) -> str:
        """An approved run in the state that the run driver would have left it in."""
        settings = Settings(_env_file=None)
        with Session(self.engine) as session, session.begin():
            loop_id = approved_run(session, settings, self.project_id)
        self.rows("UPDATE task_loops SET status = :s WHERE id = CAST(:l AS uuid)", s=status, l=loop_id)
        return loop_id

    def status(self, loop_id: str) -> str:
        return str(self.rows("SELECT status FROM task_loops WHERE id = CAST(:l AS uuid)", l=loop_id)[0]["status"])


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Home]:
    url = os.environ.get("PADOS_RC2_D4_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set PADOS_RC2_D4_TEST_DATABASE_URL to a dedicated local disposable PostgreSQL database")
    parsed = make_url(url)
    if not str(parsed.database or "").startswith("pados_rc2_d4_") or parsed.host not in {"localhost", "127.0.0.1"}:
        pytest.fail("this test requires a loopback pados_rc2_d4_* database")
    engine = create_engine(url)
    with Session(engine) as session, session.begin():
        project_id = _project(session, tmp_path / "project")
    ports = LiveRemotePorts(gateway=cast(Any, None), operational_engine=engine, presentation_dir=tmp_path / "shown",
                            keep_as_draft=draft_goal)
    yield Home(engine, ports, project_id)
    engine.dispose()


def test_a_remote_task_waits_at_home_as_a_draft_and_runs_nothing(home: Home) -> None:
    envelope = home.intent()
    request_id = home.send(envelope)
    with Session(home.engine) as session:
        [goal] = goals.list_goals(session, home.project_id)
    assert goal.current["status"] == "DRAFT"
    assert goal.current["objective"] == "Summarize the maintenance notes and tell me what is missing"
    assert not home.rows("SELECT id FROM worker_jobs WHERE project_id = CAST(:p AS uuid)")
    assert not home.rows("SELECT id FROM control_approvals WHERE project_id = CAST(:p AS uuid)")
    [task] = home.ports.task_summaries([home.project_id])
    assert task["request_id"] == request_id and task["home_goal_status"] == "DRAFT"
    assert task["assignments"] == task["artifacts"] == task["evidence"] == task["receipts"] == []


def test_a_repeated_delivery_keeps_what_the_owner_wrote(home: Home) -> None:
    envelope = home.intent()
    first = home.send(envelope)
    with Session(home.engine) as session, session.begin():
        [goal] = goals.list_goals(session, home.project_id)
        goals.edit_goal(session, home.project_id, goal.root_id, goals.GoalEdit(
            objective="Mine", desired_outcomes=["A"], success_criteria=["B"], expected_hash=goal.current["content_hash"]))
    assert home.send(envelope) == first
    with Session(home.engine) as session:
        [goal] = goals.list_goals(session, home.project_id)
    assert goal.current["objective"] == "Mine"


def test_words_a_goal_cannot_hold_stay_a_request(home: Home) -> None:
    home.send(home.intent("x" * 900))
    home.send(home.intent("tab\tand a character \x07 no goal takes"))
    with Session(home.engine) as session:
        found = goals.list_goals(session, home.project_id)
    assert [len(goal.current["objective"]) for goal in found] == [500]
    assert len(home.ports.task_summaries([home.project_id])) == 2


def test_progress_names_the_work_without_its_text_or_paths(home: Home) -> None:
    envelope = home.intent()
    request_id = home.send(envelope)
    usage = {"measured_execution": {"device": {"receipt_hash": "c" * 64}}}
    with Session(home.engine) as session, session.begin():
        approval = _approval(session, home.project_id)
    job = home.rows(
        "INSERT INTO worker_jobs (request_id, project_id, approval_id, worker_id, worker_type, status, capability_id, working_directory, "
        "isolation_type, result_summary, validation_status, routing_explanation, timeout_seconds, idempotency_key, usage_metadata) VALUES (CAST(:r AS uuid), "
        "CAST(:p AS uuid), CAST(:a AS uuid), 'device:lcn-x', 'OLLAMA', 'SUCCEEDED', 'SUMMARIZE', '/private/folder', 'READ_ONLY', 'secret result', "
        "'PASSED', 'test', 60, :k, CAST(:u AS jsonb)) RETURNING id::text AS id", r=request_id, a=approval, k=str(uuid4()), u=json.dumps(usage))[0]["id"]
    home.rows("INSERT INTO worker_job_artifacts (job_id, project_id, artifact_type, path, sha256) VALUES "
              "(CAST(:j AS uuid), CAST(:p AS uuid), 'stdout', '/private/folder/out.txt', :h)", j=job, h="D" * 64)
    [task] = home.ports.task_summaries([home.project_id])
    assert task["assignments"] == [{"worker_id": "device:lcn-x", "capability": "SUMMARIZE", "reason": "SUCCEEDED"}]
    assert task["artifacts"] == [{"artifact_id": f"stdout:{job}", "digest": "d" * 64}]
    assert task["receipts"] == [{"receipt_id": "c" * 64}] and task["evidence"][0]["summary"] == "SUCCEEDED / PASSED"
    assert "secret result" not in json.dumps(task) and "/private" not in json.dumps(task)
    with Session(home.engine) as session:  # another project sees nothing of it, even with the same ids
        other = task_progress(session, project_id=str(uuid4()), request_id=request_id, intent_id=envelope.intent_id)
    assert other["assignments"] == [] and other["home_goal_status"] is None


def _controller(home: Home) -> RemoteJobController:
    return RemoteJobController(LoopControlBackend(home.engine, cast(ExecutionBackend, NoOthers())))


def _states(controller: RemoteJobController, run_id: str, action: ControlAction) -> str:
    return controller.control(run_id=run_id, action=action, actor_id="owner").state


def test_a_running_loop_can_be_paused_and_cancelled_but_not_resumed(home: Home) -> None:
    controller, loop_id = _controller(home), home.loop("RUNNING")
    run_id = LOOP_PREFIX + loop_id
    assert _states(controller, run_id, ControlAction.PAUSE) == "PAUSED" and home.status(loop_id) == "PAUSED"
    assert _states(controller, run_id, ControlAction.RESUME) == "RESUME_UNSUPPORTED" and home.status(loop_id) == "PAUSED"
    assert _states(controller, run_id, ControlAction.CANCEL) == "CANCEL_COMPLETED" and home.status(loop_id) == "CANCELLED"
    assert _states(controller, run_id, ControlAction.CANCEL) == "JOB_ALREADY_TERMINAL"


@pytest.mark.parametrize("status", ["WAITING_HUMAN", "FAILED_RECOVERABLE"])
def test_a_loop_that_waits_for_a_person_cannot_be_moved_by_a_pause(home: Home, status: str) -> None:
    loop_id = home.loop(status)
    assert _states(_controller(home), LOOP_PREFIX + loop_id, ControlAction.PAUSE) == "PAUSE_UNSUPPORTED"
    assert home.status(loop_id) == status


def test_other_runs_and_unknown_loops_are_answered_plainly(home: Home) -> None:
    controller = _controller(home)
    assert _states(controller, "product-run", ControlAction.CANCEL) == "CANCEL_UNSUPPORTED"
    assert _states(controller, "product-run", ControlAction.PAUSE) == "PAUSE_UNSUPPORTED"
    assert _states(controller, LOOP_PREFIX + str(uuid4()), ControlAction.CANCEL) == "JOB_NOT_FOUND"


def test_only_the_loops_of_the_named_projects_are_listed(home: Home) -> None:
    loop_id = home.loop("RUNNING")
    runs = LoopRuns(home.engine)
    [row] = runs.of_projects([home.project_id])
    assert (row["run_id"], row["project_id"], row["goal"]) == (LOOP_PREFIX + loop_id, home.project_id, "Know what the note says")
    assert runs.of_projects([]) == [] and runs.of_projects([str(uuid4())]) == []
