# SPDX-License-Identifier: AGPL-3.0-only
"""What a cloud permission really changes, and writing exactly that.

A stored permission counts only while its connection is on, has the project in its scope and has the contract that the
permission names. So turning a connection on or widening its scope can bring permissions back that nobody thinks of any
more. ``planned`` computes all of it before the person is asked, and ``carry_out`` computes it again under the locks of
both documents: when it is not what was shown, nothing is written.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from pados.cli.model import with_grant
from pados.cli.model_measure import gateway_ceiling, gateway_grant, grant_gateway, read_contract
from pados.compute_node.device_registry import change_registry, load_registry, registry_path, with_node, without_node
from pados.compute_node.gateway_contract import GatewayContract
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.registry import NodeRegistration, NodeRegistry
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.providers.setup import (
    GATEWAY_KIND,
    ProviderSettings,
    ProvidersSetup,
    ProvidersSetupStore,
    SetupError,
    upsert,
)
from pados.runtime_plane.plan import gateway_model_ref

EVERY = "*"
Reach = Mapping[tuple[str, str], DataClassification]  # (model, project) and up to which level


@dataclass(frozen=True)
class Plan:
    contract: GatewayContract
    now: ProviderSettings  # a new connection: as it is made, switched off and without a project
    ready: ProviderSettings
    ref: str
    ids: tuple[str, ...]
    gains: Reach  # everything that is not usable now and will be
    outside: tuple[str, ...]  # projects that this permission has from before, and that the connection does not serve

    def extras(self, model: str) -> Reach:
        """The part of it that the person did not choose."""
        return {pair: level for pair, level in self.gains.items() if pair not in {(model, item) for item in self.ids}}


def conflict() -> SetupError:
    return SetupError("PROVIDERS_SETUP_REVISION_CONFLICT", 409)


def _both(first: tuple[str, ...], second: tuple[str, ...]) -> tuple[str, ...]:
    if EVERY in first:
        return second
    return first if EVERY in second else tuple(item for item in first if item in second)


def reach(entry: ProviderSettings, contract: GatewayContract, registry: NodeRegistry) -> Reach:
    """Every model and project that this connection serves with these permissions, by the rules of ``ModelPlanner``."""
    if not entry.enabled:
        return {}
    ceiling, prefix = gateway_ceiling(entry, contract), f"{GATEWAY_KIND}/{entry.provider_id}/"
    found: dict[tuple[str, str], DataClassification] = {}
    for node in registry.nodes:
        if not node.authorized or NodeCapability.LOCAL_INFERENCE not in node.allowed_capabilities:
            continue
        level = node.max_classification if ceiling.permits(node.max_classification) else ceiling
        for ref in node.allowed_models:
            model = ref.removeprefix(prefix).rsplit("@", 1)[0]
            if ref != gateway_model_ref(entry.provider_id, model, contract):  # also one for an earlier contract
                continue
            for project in _both(node.project_ids, entry.project_ids):
                if (model, project) not in found or level.permits(found[model, project]):
                    found[model, project] = level
    return found


def _gains(before: Reach, after: Reach) -> Reach:
    def had(pair: tuple[str, str], level: DataClassification) -> bool:
        return any(key in before and before[key].permits(level) for key in (pair, (pair[0], EVERY)))

    return {pair: level for pair, level in after.items() if not had(pair, level)}


def planned(settings: Settings, entry: ProviderSettings, contract: GatewayContract, model: str, ids: tuple[str, ...],
            registry: NodeRegistry | None = None) -> Plan:
    known = load_registry(registry_path(settings)) if registry is None else registry
    ref = gateway_model_ref(entry.provider_id, model, contract)
    scope = entry.project_ids if EVERY in entry.project_ids else tuple(dict.fromkeys((*entry.project_ids, *ids)))
    ready = entry.model_copy(update={"enabled": True, "project_ids": scope})
    granted = with_grant(known, gateway_grant(settings, ref, ids, gateway_ceiling(entry, contract)))
    after = reach(ready, contract, granted)
    outside = tuple(item for node in granted.nodes if ref in node.allowed_models for item in node.project_ids if (model, item) not in after)
    return Plan(contract, entry, ready, ref, ids, _gains(reach(entry, contract, known), after), outside)


def carry_out(settings: Settings, store: ProvidersSetupStore, plan: Plan, model: str) -> None:
    """The permission and the connection, both or none: a refused or failed change takes the permission back."""
    seen: list[NodeRegistry] = []

    def unchanged(registry: NodeRegistry) -> None:
        if planned(settings, plan.now, plan.contract, model, plan.ids, registry) != plan:
            raise conflict()
        seen.append(registry)

    def change(setup: ProvidersSetup) -> ProvidersSetup:
        entry = setup.get(plan.now.provider_id)
        if entry != plan.now or read_contract(entry) != plan.contract:
            raise conflict()
        grant_gateway(settings, plan.ref, plan.ids, gateway_ceiling(entry, plan.contract), check=unchanged)
        return upsert(setup, plan.ready)

    try:
        store.update(store.load().revision, change)
    except BaseException:  # also Ctrl+C
        if seen:
            _take_back(settings, plan, seen[0])
        raise


def _take_back(settings: Settings, plan: Plan, before: NodeRegistry) -> None:
    """Only the permission that was written here; what somebody else changed since stays."""
    node = gateway_grant(settings, plan.ref, plan.ids, gateway_ceiling(plan.now, plan.contract))
    node_id = node.node_id
    written, earlier = _node(with_grant(before, node), node_id), _node(before, node_id)

    def restore(registry: NodeRegistry) -> NodeRegistry:
        if _node(registry, node_id) != written:
            return registry
        return with_node(registry, earlier) if earlier is not None else without_node(registry, node_id)

    change_registry(registry_path(settings), restore)


def _node(registry: NodeRegistry, node_id: str) -> NodeRegistration | None:
    return next((item for item in registry.nodes if item.node_id == node_id), None)
