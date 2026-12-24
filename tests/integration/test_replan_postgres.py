# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""The new plan that a goal offers after a failed run, asked for over HTTP as the page does, on PostgreSQL (rolled back)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.loop import service as loop_service
from pados.work_management import routes
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import (  # noqa: F401
    Desk,
    _approved,
    _checked,
    _probe_output,
    _set_steps,
    desk,
)


@pytest.fixture
def client(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(routes, "models_ready", lambda *_args: False)

    @contextmanager
    def scope(_settings: Any) -> Iterator[Session]:
        yield desk.session

    app = FastAPI()
    monkeypatch.setattr(routes, "register_request_routes", lambda *_args, **_more: None)
    routes.register_work_routes(app, SimpleNamespace(), control_auth=Depends(lambda: None), session_scope=scope)
    return TestClient(app)


def test_after_a_failed_run_the_server_offers_only_what_is_left_and_it_waits_for_its_own_approval(
        desk: Desk, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.confirm()
    done, broken, after = desk.add("done"), desk.add("broken"), desk.add("after")
    desk.needs(after, broken)
    loop_id = desk.start(_approved(desk))
    _set_steps(desk, loop_id, {1: "PASSED", 2: "FAILED"})
    _checked(desk, loop_id, 1, _probe_output(tmp_path, monkeypatch, "[ok](a.md)"))
    loop_service.cancel_loop(desk.session, loop_id)
    address = f"/control/projects/{desk.project_id}/goals/{desk.goal_id}"

    page = client.get(address).json()
    assert (page["plans"][0]["state"], page["plans"][0]["loop_status"]) == ("FINISHED", "CANCELLED")  # what makes the page offer it
    offered = page["preview"]
    assert [step["task_id"] for step in offered["steps"]] == [broken, after] and offered["can_submit"] is True
    assert "broken" in offered["text"] and all(item["task_id"] != done for item in offered["steps"])

    made = client.post(address + "/plans", json={"expected_digest": offered["digest"], "idempotency_key": "from-what-is-left"})
    assert made.status_code == 200, made.text
    plan = made.json()["plans"][0]
    assert (plan["version"], plan["state"], plan["loop_id"]) == (2, "WAITING_APPROVAL", None)
    assert [step["task_id"] for step in plan["steps"]] == [broken, after]
    runs = "SELECT count(*) FROM task_loops WHERE project_id = CAST(:p AS uuid)"
    refused = client.post(f"{address}/plans/{plan['id']}/start")  # the approval of the first plan is not worth anything here
    assert refused.status_code == 409, refused.text
    assert desk.session.execute(text(runs), {"p": desk.project_id}).scalar_one() == 1

    desk.approve(plan["id"])
    started = client.post(f"{address}/plans/{plan['id']}/start")
    assert started.status_code == 200 and started.json()["loop_id"] != loop_id
    assert desk.session.execute(text(runs), {"p": desk.project_id}).scalar_one() == 2
    again = client.get(address).json()
    assert next(task for task in again["tasks"] if task["id"] == done)["state"] == "DONE"  # finished work was not run again
