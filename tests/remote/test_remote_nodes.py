# SPDX-License-Identifier: AGPL-3.0-only
"""S-49 / F-14: a remote actor sees only the compute nodes that its own projects may use."""
from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pados.compute_node.visibility import compute_node_visibility
from pados.remote.app import _nodes
from pados.remote.auth import RemoteActorRegistry
from pados.remote.deployment import check_remote_deployment
from pados.remote.routes import ACTOR_HEADER, PROOF_HEADER, register_remote_routes
from tests.remote.remote_slice_support import build_slice, hardened_settings

MINE, OTHER = "proj-remote", "proj-other"


def _node(digit: str, name: str, projects: list[str], *, authorized: bool = True) -> dict[str, Any]:
    return {"node_id": "lcn-" + digit * 20, "node_name": name, "endpoint": "http://127.0.0.1:18099",
            "auth_ref": "secretref://env/PADOS_NODE_SECRET", "authorized": authorized,
            "allowed_capabilities": ["LOCAL_INFERENCE"], "allowed_models": ["model-a"], "project_ids": projects}


@pytest.fixture
def registry(tmp_path: Path) -> str:
    path = tmp_path / "nodes.json"
    path.write_text(json.dumps({"state_dir": str(tmp_path / "state"), "nodes": [
        _node("a", "mine", [MINE]), _node("b", "other", [OTHER]), _node("c", "shared", ["*"]),
        _node("d", "mine-not-authorized", [MINE], authorized=False), _node("e", "nobody", [])]}), encoding="utf-8")
    probes = tmp_path / "state"
    probes.mkdir(exist_ok=True)
    return str(path)


def _names(view: dict[str, Any]) -> list[str]:
    return [node["node_name"] for node in view["nodes"]]


def test_the_home_computer_still_sees_every_node(registry: str) -> None:
    assert _names(compute_node_visibility(registry)) == ["mine", "other", "shared", "mine-not-authorized", "nobody"]


@pytest.mark.parametrize(("projects", "seen"), [
    ({MINE}, ["mine", "shared"]), ({OTHER}, ["other", "shared"]), ({MINE, OTHER}, ["mine", "other", "shared"]),
    ({"*"}, []), (set(), []),
])
def test_a_remote_actor_sees_the_nodes_of_its_projects(registry: str, projects: set[str], seen: list[str]) -> None:
    view = _nodes(SimpleNamespace(compute_nodes_config=registry), frozenset(projects))  # type: ignore[arg-type]
    assert _names(view) == seen
    assert all("last_execution" not in node for node in view["nodes"])
    assert "18099" not in json.dumps(view) and "lcn-" + "d" * 20 not in json.dumps(view)


def test_a_model_the_project_may_not_use_is_not_named(registry: str, monkeypatch: pytest.MonkeyPatch) -> None:
    models = [{"model_id": name, "availability": "AVAILABLE"} for name in ("model-a", "model-b")]
    monkeypatch.setattr("pados.compute_node.visibility.load_probe", lambda *_: {"descriptor": {
        "models": models, "capabilities": ["LOCAL_INFERENCE", "OCR"]}})
    node = _nodes(SimpleNamespace(compute_nodes_config=registry), frozenset({MINE}))["nodes"][0]  # type: ignore[arg-type]
    assert [model["model_id"] for model in node["models"]] == ["model-a"]
    assert node["capabilities"] == ["LOCAL_INFERENCE"]


@pytest.mark.parametrize("path", ["/remote/v1/nodes", "/remote/v1/mission-control"])
def test_both_routes_ask_for_the_projects_of_the_signed_in_actor(tmp_path: Path, registry: str, path: str) -> None:
    s = build_slice(tmp_path / "slice")
    value = secrets.token_hex(16)
    s.service.registry = RemoteActorRegistry.from_mapping({"actors": [
        {"actor_id": "other", "credential_hash": hashlib.sha256(value.encode()).hexdigest(), "projects": [OTHER]}]})
    app, settings = FastAPI(), hardened_settings()
    register_remote_routes(app, settings, service=s.service,
                           deployment=check_remote_deployment(settings, remote_bind_host="100.64.0.10"),
                           nodes=lambda projects: _nodes(SimpleNamespace(compute_nodes_config=registry), projects))  # type: ignore[arg-type]
    body = TestClient(app).get(path, headers={ACTOR_HEADER: "other", PROOF_HEADER: value}).json()
    assert _names(body["nodes"] if path.endswith("control") else body) == ["other", "shared"]
