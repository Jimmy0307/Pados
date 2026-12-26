# SPDX-License-Identifier: AGPL-3.0-only
"""Provider removal, the protected launch entry, the model list and capacity over the real app (no database)."""
from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pados.cli.runtime import configure_launch
from pados.compute_node.line_stream import CancelToken
from pados.identity.scopes import SESSION_ALLOWED, SESSION_DENIED
from pados.providers.setup import ProvidersSetupStore
from pados.runtime_plane.capacity import reservation_book
from pados.local_intelligence.bench_tasks import BENCHMARK_VERSION
from pados.runtime_plane.models import AUTHORIZE, BLOCKED, MEASURE, READY, REGISTER, next_step
from pados.runtime_plane.reservations import Demand

OPERATOR = "runtime-plane-operator-value"
HEADERS = {"X-PADOS-Control-Token": OPERATOR}
LAN = {"kind": "openai_compatible", "endpoint": "http://127.0.0.1:9", "context_window": 8192}


class World:
    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from pados.api import app as api_app
        from pados.config import Settings

        monkeypatch.setenv("PADOS_HOME", str(folder / "home"))
        monkeypatch.setenv("PADOS_CONFIG_FILE", str(folder / "home" / "pados.env"))
        self.settings = Settings(
            _env_file=None, PADOS_CONTROL_API_TOKEN_HASH=hashlib.sha256(OPERATOR.encode()).hexdigest().upper(),
            PADOS_PROVIDERS_SETUP=str(folder / "local" / "providers.json"), OLLAMA_BASE_URL="http://127.0.0.1:9",
            PADOS_COMPUTE_NODES_CONFIG=str(folder / "nodes.json"))
        monkeypatch.setattr(api_app, "get_settings", lambda: self.settings)
        self.folder, self.client = folder, TestClient(api_app.create_app(), headers=HEADERS)
        self.store = ProvidersSetupStore(self.settings.providers_setup_path)

    def put(self, provider_id: str, **body: Any) -> Any:
        return self.client.put(f"/control/providers/{provider_id}",
                               json={"expected_revision": self.store.load().revision, **body})

    def remove(self, provider_id: str) -> Any:
        return self.client.delete(f"/control/providers/{provider_id}",
                                  params={"expected_revision": self.store.load().revision})


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    yield World(tmp_path, monkeypatch)


def test_an_unused_provider_is_removed_and_a_stale_page_cannot_remove_it(world: World) -> None:
    assert world.put("lan", **LAN).status_code == 200
    stale = world.client.delete("/control/providers/lan", params={"expected_revision": 0})
    assert stale.status_code == 409 and world.store.load().get("lan") is not None
    assert world.remove("lan").json()["removed"] == "lan" and world.store.load().get("lan") is None
    assert world.remove("lan").status_code == 404


def test_a_provider_in_use_is_refused_with_what_ends_each_use(world: World) -> None:
    assert world.put("lan", **LAN).status_code == 200
    ref = "openai_compatible/m@sha256:" + "a" * 64
    (world.folder / "nodes.json").write_text(json.dumps({
        "schema_version": "pados.compute-nodes.registry.v1", "state_dir": str(world.folder / "state"), "nodes": [{
            "node_id": "lcn-" + "0" * 20, "endpoint": "http://127.0.0.1:9", "auth_ref": "secretref://env/PADOS_TEST_NODE_KEY",
            "authorized": True, "allowed_capabilities": ["LOCAL_INFERENCE"], "max_classification": "INTERNAL",
            "project_ids": ["*"], "allowed_models": [ref], "security_profile": "LOCAL_SINGLE_USER"}]}), encoding="utf-8")
    with reservation_book(world.settings).reserve(Demand("lan", "m", "CHAT", hold_seconds=30), CancelToken()):
        capacity = world.client.get("/control/model-capacity").json()
        refused = world.remove("lan")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "PROVIDER_IN_USE"
    assert [(item["kind"], item["command"]) for item in refused.json()["detail"]["uses"]] == [
        ("AUTHORIZED_MODEL", f"pados model revoke {ref}"), ("CALL", None)]
    (ticket,) = capacity["tickets"]
    assert ticket["state"] == "ACTIVE" and "owner_pid" not in ticket and capacity["exclusive_session"] is False
    assert world.store.load().get("lan") is not None


def test_the_ollama_entry_from_the_settings_cannot_be_removed_back_to_enabled(world: World) -> None:
    disabled = world.client.post("/control/providers/ollama-local/disable", json={"expected_revision": 0})
    assert disabled.status_code == 200
    assert world.remove("ollama-local").json()["detail"] == "PROVIDER_COMES_FROM_SETTINGS"
    assert world.store.load().get("ollama-local").enabled is False  # type: ignore[union-attr]


def test_the_api_can_neither_set_nor_move_nor_drop_what_pados_may_run(world: World) -> None:
    model = world.folder / "m.gguf"
    launch = {"executable": sys.executable, "model": str(model), "context_tokens": 8192}
    world.store.update(0, lambda setup: configure_launch(setup, "native", 18123, launch))
    kept = {"kind": "llama_cpp_native", "endpoint": "http://127.0.0.1:18123"}
    assert world.put("native", **kept, launch={"executable": "x", "model": "y"}).status_code == 422
    moved = world.put("native", **{**kept, "endpoint": "http://127.0.0.1:18124"})
    assert moved.json()["detail"] == "PROVIDER_LAUNCH_IS_SET_AT_THE_TERMINAL"
    assert world.put("native", **kept, display_name="Renamed").status_code == 200
    item = world.store.load().get("native")
    assert item is not None and item.launch is not None and item.launch.executable == sys.executable
    assert item.display_name == "Renamed"
    shown = world.client.get("/control/models").json()["runtimes"]["native"]
    assert shown == {"managed": True, "state": "STOPPED", "started_at": None, "model": "m.gguf"}
    assert world.client.post("/control/providers/native/stop").json()["detail"] == "RUNTIME_NOT_STARTED_BY_PADOS"


def test_changing_routes_are_denied_to_sessions() -> None:
    for key in [("DELETE", "/control/providers/{provider_id}"), ("POST", "/control/providers/{provider_id}/start"),
                ("POST", "/control/providers/{provider_id}/stop"), ("PUT", "/control/model-prices"),
                ("DELETE", "/control/model-prices"), ("DELETE", "/control/chat/conversations/{conversation_id}")]:
        assert key in SESSION_DENIED and key not in SESSION_ALLOWED


@pytest.mark.parametrize("price", ["-1", "NaN", "Infinity", "1000001", "x"])
def test_an_impossible_price_is_refused_before_the_database(world: World, price: str) -> None:
    body = {"provider_id": "p", "model_name": "m", "currency": "TWD", "input_per_million": price, "output_per_million": "1"}
    assert world.client.put("/control/model-prices", json=body).status_code == 422


ROW = {"model": "tiny:1b", "model_ref": None, "digest": "a" * 64, "governance": "NOT_MEASURED", "profile_id": None, "reasons": []}
REPORT = {"path": "C:/x y/R.json", "profile_id": "mcp-1", "kind": "ollama", "digest": "sha256:" + "a" * 64,
          "runtime_version": "0.40.0"}


@pytest.mark.parametrize(("row", "reports", "step", "command"), [
    ({}, [], MEASURE, "pados model measure p tiny:1b"),
    ({}, [REPORT], REGISTER, 'pados model register "C:/x y/R.json" --profile-id mcp-1'),
    ({}, [{**REPORT, "runtime_version": "0.39.0"}], MEASURE, "pados model measure p tiny:1b"),
    ({"governance": "MEASURED_NOT_APPLICABLE", "profile_id": "mcp-1", "reasons": ["RUNTIME_VERSION_NOT_MEASURED"]},
     [REPORT], MEASURE, "pados model measure p tiny:1b"),
    ({"governance": "MEASURED_NOT_APPLICABLE", "reasons": ["DEVICE_PROFILE_STALE"]}, [], BLOCKED, None),
    ({"governance": "MEASURED_NOT_AUTHORIZED", "model_ref": "ollama/tiny:1b@sha256:a"}, [], AUTHORIZE,
     "pados model authorize ollama/tiny:1b@sha256:a --project <project id>"),
    ({"governance": "AUTHORIZED_AND_MEASURED"}, [], READY, None),
    ({"digest": None}, [], BLOCKED, None)])
def test_the_next_step_is_exact(row: dict[str, Any], reports: list[dict[str, Any]], step: str, command: str | None) -> None:
    found = next_step("p", "ollama", "0.40.0", {**ROW, **row}, reports)
    assert (found["step"], found["command"]) == (step, command)


def test_a_ready_model_with_a_doubtful_memory_gets_the_newer_measurement_offered() -> None:
    row = {**ROW, "governance": "AUTHORIZED_AND_MEASURED"}
    new, old = {**REPORT, "benchmark": BENCHMARK_VERSION}, {**REPORT, "benchmark": "1.1.0"}
    assert next_step("p", "ollama", "0.40.0", row, [new], doubtful=True)["step"] == REGISTER
    assert next_step("p", "ollama", "0.40.0", row, [old], doubtful=True)["step"] == READY
    assert next_step("p", "ollama", "0.40.0", row, [new])["step"] == READY
    assert next_step("p", "ollama", "0.41.0", row, [new], doubtful=True)["step"] == READY
