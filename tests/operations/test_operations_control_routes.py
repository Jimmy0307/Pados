# SPDX-License-Identifier: AGPL-3.0-only
"""The Operations routes over HTTP: what a paired browser may do, and that deleting needs the control token."""
from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pados.operations import storage_usage
from pados.operations import storage_cleanup
from tests.identity.conftest import make_harness  # noqa: F401 - fixture
from tests.identity.identity_support import ORIGIN, TOKEN_HEADERS, Harness

READS = ("health", "summary", "storage/cleanup", "storage/duplicates", "backups", "identity-audit")


@pytest.fixture
def world(make_harness: Callable[..., Harness], tmp_path: Path,  # noqa: F811
          monkeypatch: pytest.MonkeyPatch) -> tuple[Harness, Path]:
    monkeypatch.delenv("PADOS_HOME", raising=False)
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    monkeypatch.setattr(storage_cleanup, "app_root", lambda: tmp_path)  # the checkout, whose own folder is `runtime`
    cached = tmp_path / "runtime" / "cache" / "old.bin"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"x" * 10)
    old = time.time() - 40 * 86400
    os.utime(cached, (old, old))
    return make_harness(PADOS_ARTIFACT_ROOT=str(tmp_path / "runtime" / "artifacts"), PADOS_DB_PORT="1",
                        PADOS_BACKUP_ROOT=str(tmp_path / "backups"), PADOS_PRODUCT_WORKSPACE_ROOT=""), cached


def _session(harness: Harness) -> tuple[TestClient, dict[str, str]]:
    client = TestClient(harness.app, raise_server_exceptions=False)
    paired = harness.pair(client, harness.mint(client))
    return client, {"Origin": ORIGIN, "X-PADOS-CSRF": str(paired.json()["csrf_token"]), "Sec-Fetch-Site": "same-origin"}


def test_a_paired_browser_reads_everything_and_nobody_else_does(world: tuple[Harness, Path]) -> None:
    harness, _ = world
    client, _headers = _session(harness)
    stranger = TestClient(harness.app, raise_server_exceptions=False)
    for name in READS:
        assert stranger.get(f"/control/operations/{name}").status_code == 403
        answer = client.get(f"/control/operations/{name}")
        assert answer.status_code == 200, (name, answer.text)


def test_only_the_control_token_deletes_and_only_what_was_shown(world: tuple[Harness, Path]) -> None:
    harness, cached = world
    client, headers = _session(harness)
    plan = client.get("/control/operations/storage/cleanup").json()["plan"]
    body = {"plan_hash": plan["plan_hash"], "generated_at": plan["generated_at"]}
    refused = client.post("/control/operations/storage/cleanup", json=body, headers=headers)
    assert refused.status_code == 403 and "SESSION_SCOPE_DENIED" in refused.text and cached.exists()
    token = TestClient(harness.app, raise_server_exceptions=False)
    wrong = token.post("/control/operations/storage/cleanup", json={**body, "plan_hash": "0" * 64}, headers=TOKEN_HEADERS)
    assert wrong.status_code == 409 and "STORAGE_PLAN_CHANGED" in wrong.text and cached.exists()
    done = token.post("/control/operations/storage/cleanup", json=body, headers=TOKEN_HEADERS)
    assert done.status_code == 200 and done.json()["result"]["deleted"] == 1 and not cached.exists()
    assert token.post("/control/operations/storage/cleanup", json=body, headers=TOKEN_HEADERS).status_code == 409


def test_health_is_shown_even_when_it_is_bad(world: tuple[Harness, Path]) -> None:
    client, _ = _session(world[0])
    health = client.get("/control/operations/health").json()["health"]
    assert health["status"] == "NOT_READY" and any(check["status"] == "FAILED" for check in health["checks"])
    assert client.get("/health/ready").status_code == 503


def test_the_audit_says_when_the_database_is_away(world: tuple[Harness, Path]) -> None:
    client, _ = _session(world[0])  # pairing left events in the spool, and the database port is closed
    body = client.get("/control/operations/identity-audit", params={"event_type": "SESSION_CREATED"}).json()
    assert body["available"] is False and body["events"] == [] and body["waiting_bytes"] > 0
    assert client.get("/control/operations/identity-audit", params={"event_type": "NOPE"}).status_code == 422


def test_backup_names_are_checked_and_unknown_ones_are_404(world: tuple[Harness, Path]) -> None:
    client, headers = _session(world[0])
    for name in ("nothing", "..%2Fsecret", "%2E%2E"):
        assert client.post(f"/control/operations/backups/{name}/verify", headers=headers).status_code in {404, 405}


def test_equal_files_are_reported_and_a_remote_model_server_is_not_asked(tmp_path: Path) -> None:
    from pados.config import Settings

    for name, data in (("a", b"same"), ("b", b"same"), ("c", b"else"), ("d", b"alone!")):
        (tmp_path / name).write_bytes(data)
    found = storage_usage.duplicates([tmp_path])
    assert found["groups_found"] == 1 and found["extra_bytes"] == 4 and found["complete"]
    assert found["groups"][0]["copies"] == 2 and found["action"] == "REPORT_ONLY"

    def never(_url: str) -> bytes:
        raise AssertionError("asked a server on another computer")

    away = storage_usage._ollama(Settings(_env_file=None, OLLAMA_BASE_URL="http://192.0.2.9:11434"), never)
    assert away["status"] == "NOT_THIS_COMPUTER"
    local = storage_usage._ollama(Settings(_env_file=None, OLLAMA_BASE_URL="http://127.0.0.1:11434"),
                                  lambda _url: b'{"models": [{"size": 7}, {"size": 5}]}')
    assert (local["bytes"], local["models"]) == (12, 2)


def test_budget_states() -> None:
    states = [storage_usage._budget_state(used, limit) for used, limit in ((5, None), (None, 10), (5, 10), (9, 10), (11, 10))]
    assert states == ["NO_BUDGET", "UNKNOWN", "WITHIN_BUDGET", "NEAR_BUDGET", "OVER_BUDGET"]


def test_a_folder_is_shown_without_the_name_of_the_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.operations.control_routes import shown_path

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "somebody")
    assert shown_path(tmp_path / "somebody" / "PADOS" / "backups") == "$HOME/PADOS/backups"
    assert shown_path(tmp_path / "elsewhere") == str(tmp_path / "elsewhere")
