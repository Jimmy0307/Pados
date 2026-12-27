# SPDX-License-Identifier: AGPL-3.0-only
"""Which models a project may use: measured and authorized for local ones, a contract-bound authorization for a gateway.
The runtime and the device are loopback stand-ins; every check is the real one."""
from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "local_intelligence"))
from fake_ollama import FakeOllama  # noqa: E402
from live_chain_support import Clock, fake_profiler, persist, rehearsal_profile  # noqa: E402

from pados.compute_node.circuit import reset_circuits  # noqa: E402
from pados.compute_node.gateway_contract import load_gateway_contract  # noqa: E402
from pados.config import Settings  # noqa: E402
from pados.enterprise.classification import DataClassification  # noqa: E402
from pados.local_intelligence.live import LiveLocalState  # noqa: E402
from pados.providers import execution_binding, selection  # noqa: E402
from pados.providers.execution_binding import ExecutionBindingRefused  # noqa: E402
from pados.providers.setup import ProvidersSetupStore, parse_settings, upsert  # noqa: E402
from pados.runtime_plane import plan as plan_module  # noqa: E402
from pados.runtime_plane.plan import CallPlan, ModelPlanner, gateway_model_ref  # noqa: E402
from tests.compute_node.gateway_support import KEY_ENV, running_sim, sim_contract, sim_key  # noqa: E402

PROJECT, OTHER = "00000000-0000-4000-8000-0000000000a1", "00000000-0000-4000-8000-0000000000a2"
INTERNAL, CONFIDENTIAL = DataClassification.INTERNAL, DataClassification.CONFIDENTIAL
PROFILE = rehearsal_profile()


class World:
    def __init__(self, folder: Path, url: str, port: int) -> None:
        self.folder, self.url = folder, url
        self.settings = Settings(_env_file=None, PADOS_MODEL_CATALOG=str(folder / "catalog.json"),
                                 PADOS_COMPUTE_NODES_CONFIG=str(folder / "nodes.json"), OLLAMA_BASE_URL=url,
                                 PADOS_PROVIDERS_SETUP=str(folder / "providers.json"))
        self.contract = folder / "gateway.json"
        self.contract.write_text(json.dumps(sim_contract(f"http://127.0.0.1:{port}")), encoding="utf-8")
        self.nodes: list[dict[str, Any]] = []
        self.planner = ModelPlanner(self.settings)
        self.gateway(max_classification="INTERNAL")

    def gateway(self, **change: Any) -> None:
        store = ProvidersSetupStore(self.settings.providers_setup_path)
        item = parse_settings({"provider_id": "sim-gw", "kind": "enterprise_gateway", "enabled": True,
                               "contract_path": str(self.contract), "project_ids": ["*"], **change})
        store.update(store.load().revision, lambda setup: upsert(setup, item))

    def authorize(self, ref: str, *, ceiling: str = "INTERNAL") -> None:
        self.nodes.append({
            "node_id": f"lcn-{len(self.nodes):020d}", "endpoint": self.url, "auth_ref": "secretref://env/PADOS_TEST_NODE_KEY",
            "authorized": True, "allowed_capabilities": ["LOCAL_INFERENCE"], "max_classification": ceiling,
            "project_ids": [PROJECT], "allowed_models": [ref], "security_profile": "LOCAL_SINGLE_USER"})
        (self.folder / "nodes.json").write_text(json.dumps({
            "schema_version": "pados.compute-nodes.registry.v1", "state_dir": str(self.folder / "state"),
            "nodes": self.nodes}), encoding="utf-8")

    def options(self, project: str = PROJECT, level: DataClassification = INTERNAL) -> dict[str, dict[str, Any]]:
        return {row["provider_id"]: row for row in self.planner.options(project_id=project, classification=level)}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    reset_circuits()
    selection._LIVE_STATES.clear()
    clock, key = Clock(), sim_key()
    clock.now = datetime.now(UTC)
    monkeypatch.setenv(KEY_ENV, key)
    real = selection.live_state

    def live(chosen: Any) -> LiveLocalState:
        made = real(chosen)
        return LiveLocalState(profiler=fake_profiler(clock), endpoints=made.endpoints, clock=clock)

    monkeypatch.setattr(execution_binding, "live_state", live)
    persist(tmp_path / "catalog.json", PROFILE)
    with FakeOllama(present=True) as runtime, running_sim(key) as port:
        yield World(tmp_path, runtime.url, port)
    selection._LIVE_STATES.clear()
    reset_circuits()


def test_a_measured_model_is_offered_only_after_its_own_authorization(world: World) -> None:
    assert world.options()["ollama-local"]["code"] == "MODEL_NOT_AUTHORIZED"
    world.authorize(PROFILE.artifact.model_ref)
    row = world.options()["ollama-local"]
    assert row["usable"] is True and row["measured"] is True and row["streaming"] is True, row
    assert row["profile_id"] == PROFILE.profile_id and row["max_output_tokens"] <= 768
    assert world.options(project=OTHER)["ollama-local"]["code"] == "MODEL_NOT_AUTHORIZED"
    assert world.options(level=CONFIDENTIAL)["ollama-local"]["usable"] is False


def test_a_gateway_model_needs_an_authorization_of_the_contract_as_it_is_now(world: World) -> None:
    ref = gateway_model_ref("sim-gw", "sim-large", load_gateway_contract(str(world.contract)))
    assert "sim-gw" not in world.options()  # nothing is offered because a gateway merely lists it
    world.authorize(ref)
    row = world.options()["sim-gw"]
    assert row["usable"] is True and row["measured"] is False and row["streaming"] is False, row
    edited = json.loads(world.contract.read_text(encoding="utf-8"))
    edited["max_context_tokens"] = edited.get("max_context_tokens", 32768) // 2
    world.contract.write_text(json.dumps(edited), encoding="utf-8")
    assert world.options()["sim-gw"]["code"] == "MODEL_NOT_AUTHORIZED"


def test_the_owners_lower_ceiling_wins_over_contract_and_authorization(world: World) -> None:
    world.authorize(gateway_model_ref("sim-gw", "sim-large", load_gateway_contract(str(world.contract))))
    world.gateway(max_classification="PUBLIC")
    assert world.options()["sim-gw"]["code"] == "PROVIDER_CLASSIFICATION_NOT_ADMITTED"
    world.gateway(max_classification="INTERNAL", enabled=False)
    assert world.options()["sim-gw"]["code"] == "PROVIDER_DISABLED"


def test_a_fallback_passes_every_check_itself(world: World) -> None:
    world.authorize(PROFILE.artifact.model_ref)
    ref = gateway_model_ref("sim-gw", "sim-large", load_gateway_contract(str(world.contract)))
    chosen = world.planner.plan(world.planner.find("ollama-local", PROFILE.artifact.model_ref), project_id=PROJECT,
                                classification=INTERNAL)
    assert list(world.planner.fallbacks(chosen, project_id=PROJECT)) == []
    world.authorize(ref)
    assert [plan.model_ref for plan in world.planner.fallbacks(chosen, project_id=PROJECT)] == [ref]
    assert list(world.planner.fallbacks(chosen, project_id=OTHER)) == []


def test_an_authorization_for_this_computer_does_not_reach_another_address(world: World) -> None:
    world.authorize(PROFILE.artifact.model_ref)
    found = world.planner.find("ollama-local", PROFILE.artifact.model_ref)
    moved = replace(found, provider=found.provider.model_copy(update={"endpoint": "http://runtime.example.test:11434"}))
    with pytest.raises(ExecutionBindingRefused, match="MODEL_ENDPOINT_NOT_LOCAL"):
        world.planner.plan(moved, project_id=PROJECT, classification=INTERNAL)


def test_an_unknown_model_is_not_offered(world: World) -> None:
    with pytest.raises(ExecutionBindingRefused, match="MODEL_NOT_OFFERED"):
        world.planner.find("ollama-local", "ollama/invented@sha256:0")


# --- the check before every attempt -----------------------------------------------------------------------------------
def _gateway(world: World) -> CallPlan:
    ref = gateway_model_ref("sim-gw", "sim-large", load_gateway_contract(str(world.contract)))
    world.authorize(ref)
    return world.planner.plan(world.planner.find("sim-gw", ref), project_id=PROJECT, classification=INTERNAL)


def _local(world: World) -> CallPlan:
    ref = PROFILE.artifact.model_ref
    world.authorize(ref)
    return world.planner.plan(world.planner.find("ollama-local", ref), project_id=PROJECT, classification=INTERNAL)


def _recheck(world: World, plan: CallPlan) -> str | None:
    try:
        world.planner.recheck(plan, project_id=PROJECT)
    except ExecutionBindingRefused as exc:
        return exc.refusal.code
    return None


def test_the_contract_that_was_authorized_is_the_one_that_is_used(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The file is replaced right after it was read: a second reading would send to another address."""
    ref = gateway_model_ref("sim-gw", "sim-large", load_gateway_contract(str(world.contract)))
    world.authorize(ref)
    real, address = plan_module.load_gateway_contract, json.loads(world.contract.read_text(encoding="utf-8"))["base_url"]

    def replaced(path: str) -> Any:
        found = real(path)
        world.contract.write_text(json.dumps(sim_contract("https://elsewhere.example")), encoding="utf-8")
        return found

    candidate = world.planner.find("sim-gw", ref)
    monkeypatch.setattr(plan_module, "load_gateway_contract", replaced)
    made = world.planner.plan(candidate, project_id=PROJECT, classification=INTERNAL)
    assert made.gateway is not None and made.gateway.contract.base_url == address


def test_a_gateway_plan_is_refused_again_when_the_owner_changed_something(world: World) -> None:
    made = _gateway(world)
    assert _recheck(world, made) is None
    world.gateway(max_classification="PUBLIC")
    assert _recheck(world, made) == "PROVIDER_CLASSIFICATION_NOT_ADMITTED"
    world.gateway(project_ids=[OTHER])
    assert _recheck(world, made) == "PROVIDER_PROJECT_NOT_IN_SCOPE"
    world.gateway(enabled=False)
    assert _recheck(world, made) == "PROVIDER_DISABLED"
    world.gateway(max_classification="INTERNAL")
    world.contract.write_text(json.dumps(sim_contract("https://elsewhere.example")), encoding="utf-8")
    assert _recheck(world, made) == "MODEL_NOT_AUTHORIZED"


def test_a_plan_is_refused_again_when_its_authorization_was_taken_back(world: World) -> None:
    for made in (_gateway(world), _local(world)):
        assert _recheck(world, made) is None
        nodes = world.folder / "nodes.json"
        kept = nodes.read_text(encoding="utf-8")
        nodes.write_text(kept.replace('"authorized": true', '"authorized": false'), encoding="utf-8")
        assert _recheck(world, made) in {"MODEL_NOT_AUTHORIZED", "MODEL_NOT_OFFERED"}
        nodes.write_text(kept, encoding="utf-8")


def test_a_local_plan_is_refused_again_when_its_server_was_disabled_or_moved(world: World) -> None:
    made, store = _local(world), ProvidersSetupStore(world.settings.providers_setup_path)

    def change(**values: Any) -> None:
        item = parse_settings({"provider_id": "ollama-local", "kind": "ollama", "enabled": True, "endpoint": world.url,
                               "project_ids": ["*"], "max_classification": "INTERNAL", **values})
        store.update(store.load().revision, lambda setup: upsert(setup, item))

    change()
    assert _recheck(world, made) is None
    change(endpoint="http://127.0.0.1:9")
    assert _recheck(world, made) == "MODEL_NOT_OFFERED"
    change(enabled=False)
    assert _recheck(world, made) == "PROVIDER_DISABLED"


@pytest.mark.parametrize("change", [{"limits": {"max_output_tokens": 128}}, {"context_window": 1024}, {"limits": {"max_concurrent_calls": 1}}])
def test_a_gateway_plan_that_asks_for_more_than_the_limits_of_now_is_refused(world: World, change: dict[str, Any]) -> None:
    world.gateway(max_classification="INTERNAL", limits={"max_concurrent_calls": 2})
    made = _gateway(world)
    world.gateway(max_classification="INTERNAL", **change)
    assert _recheck(world, made) == "MODEL_LIMITS_CHANGED"
    assert _recheck(world, _gateway(world)) is None  # a new plan has the limits of now
    world.gateway(max_classification="INTERNAL", limits={"max_concurrent_calls": 2})
    assert _recheck(world, made) is None


@pytest.mark.parametrize("change", [{"limits": {"max_output_tokens": 128}}, {"context_window": 256}])
def test_a_local_plan_that_asks_for_more_than_the_limits_of_now_is_refused(world: World, change: dict[str, Any]) -> None:
    made, store = _local(world), ProvidersSetupStore(world.settings.providers_setup_path)
    item = parse_settings({"provider_id": "ollama-local", "kind": "ollama", "enabled": True, "endpoint": world.url,
                           "project_ids": ["*"], "max_classification": "INTERNAL", **change})
    store.update(store.load().revision, lambda setup: upsert(setup, item))
    assert _recheck(world, made) == "MODEL_LIMITS_CHANGED"
