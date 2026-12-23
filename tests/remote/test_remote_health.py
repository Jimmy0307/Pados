# SPDX-License-Identifier: AGPL-3.0-only
"""C07: the remote listener reports its own readiness, only to an authenticated actor and with codes only."""
from __future__ import annotations

from pathlib import Path

import pytest

from pados.operability import health as contract
from pados.remote import health as remote_health

from .remote_slice_support import build_slice


@pytest.fixture(autouse=True)
def _fresh_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote_health, "_probe", contract.SharedProbe())


def test_an_actor_reads_the_schema_and_nobody_else_does(tmp_path: Path) -> None:
    s = build_slice(tmp_path)
    assert s.client.get("/remote/v1/health").status_code == 401
    answer = s.client.get("/remote/v1/health", headers=s.viewer_headers)
    body = answer.json()
    assert body["schema_version"] == "pados.health.v1" and body["service"] == "pados-remote"
    names = {check["name"] for check in body["checks"]}
    assert {"remote_listener", "operational_database", "proof_database", "step_up_presence", "connectivity"} <= names


def test_a_database_that_does_not_answer_makes_the_listener_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(_settings: object) -> object:
        raise ConnectionError("host=192.0.2.3 password=hunter2hunter2")

    monkeypatch.setattr(remote_health, "system_health", down)
    s = build_slice(tmp_path)
    answer = s.client.get("/remote/v1/health", headers=s.owner_headers)
    assert answer.status_code == 503 and answer.json()["status"] == "NOT_READY"
    assert "hunter2" not in answer.text and "192.0.2.3" not in answer.text
