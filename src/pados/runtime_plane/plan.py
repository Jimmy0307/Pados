# SPDX-License-Identifier: AGPL-3.0-only
"""Which model may answer in one project, and why another may not.

A local model needs what it needs everywhere in PADOS: a registered measurement that binds to the running runtime and
this device, and an authorization that names the exact artifact (``resolve_bound_execution`` decides, not this module).

A model behind an enterprise gateway cannot be measured on this machine. It is offered only when a person authorized
exactly this provider, model name and contract content at the terminal (``pados model authorize-gateway``), and it is
always shown as not measured. The contract's and the owner's classification ceilings both apply.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.compute_node.gateway import GatewayBackend
from pados.compute_node.gateway_contract import ContractError, GatewayContract, load_gateway_contract
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.registry import NodeRegistration, NodeRegistry
from pados.compute_node.streaming import STREAMING_FAMILIES
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.exclusive_inference.live import running_model
from pados.local_intelligence.catalog_store import CatalogStoreError, ModelCatalogStore
from pados.local_intelligence.declared_identity import identity_basis
from pados.local_intelligence.runtimes import loopback_endpoint
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.execution_binding import (
    MODEL_AUTHORIZATION_STORE_INVALID,
    MODEL_CATALOG_STORE_INVALID,
    MODEL_NOT_AUTHORIZED,
    PROVIDER_CLASSIFICATION_NOT_ADMITTED,
    PROVIDER_DISABLED,
    PROVIDER_PROJECT_NOT_IN_SCOPE,
    INTENT_REQUIREMENTS,
    REQUEST_CLASSIFICATION,
    BoundExecution,
    ExecutionBindingRefused,
    ExecutionIntent,
    refuse,
    resolve_bound_execution,
    selection_of,
)
from pados.providers.setup import GATEWAY_KIND, SESSION_PROVIDER_ID, ProviderSettings, ProvidersSetupStore
from pados.resources.capability_profile import MeasuredCapability, ModelCapabilityProfile
from pados.runtime_plane.suitability import Suitability, suitability

GATEWAY_CONTRACT_INVALID = "GATEWAY_CONTRACT_INVALID"
MODEL_NOT_OFFERED = "MODEL_NOT_OFFERED"
MODEL_LIMITS_CHANGED = "MODEL_LIMITS_CHANGED"
MODEL_ENDPOINT_NOT_LOCAL = "MODEL_ENDPOINT_NOT_LOCAL"
GATEWAY_OUTPUT_TOKENS = 768


@dataclass(frozen=True)
class CallPlan:
    """One authorized way to make a call."""

    provider: ProviderSettings
    model: str
    model_ref: str
    context_window: int
    max_output_tokens: int
    classification: DataClassification
    bound: BoundExecution | None = None
    gateway: GatewayBackend | None = None

    def view(self) -> dict[str, Any]:
        return {"provider_id": self.provider.provider_id, "provider_kind": self.provider.kind, "model": self.model,
                "model_ref": self.model_ref, "measured": self.bound is not None, "streaming": self.bound is not None,
                "identity": identity_basis(self.provider.kind) if self.bound is not None else "GATEWAY_REPORTED",
                "profile_id": self.bound.profile_id if self.bound is not None else None,
                "context_window": self.context_window, "max_output_tokens": self.max_output_tokens}


@dataclass(frozen=True)
class Candidate:
    provider: ProviderSettings
    model: str
    model_ref: str


def gateway_model_ref(provider_id: str, model: str, contract: GatewayContract) -> str:
    """Names the contract's content too: an edited contract (address, route, policy) needs a new authorization."""
    content = json.dumps(contract.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return f"{GATEWAY_KIND}/{provider_id}/{model}@sha256:{hashlib.sha256(content.encode()).hexdigest()}"


def _profiles(settings: Settings) -> tuple[ModelCapabilityProfile, ...]:
    path = settings.model_catalog_path.strip()
    if not path or not Path(path).exists():  # nothing was ever registered
        return ()
    try:
        return tuple(ModelCatalogStore(Path(path)).load().capability_profiles())
    except (CatalogStoreError, OSError, ValueError):
        raise refuse(MODEL_CATALOG_STORE_INVALID) from None


def _registrations(settings: Settings) -> tuple[NodeRegistration, ...]:
    path = settings.compute_nodes_config.strip()
    if not path or not Path(path).exists():  # nothing was ever authorized
        return ()
    try:
        return NodeRegistry.load(path).nodes
    except (OSError, ValueError):
        raise refuse(MODEL_AUTHORIZATION_STORE_INVALID) from None


def _authorizes(node: NodeRegistration, ref: str, project_id: str, classification: DataClassification) -> bool:
    return (node.authorized and node.admits_project(project_id) and ref in node.allowed_models
            and NodeCapability.LOCAL_INFERENCE in node.allowed_capabilities
            and node.max_classification.permits(classification))


class ModelPlanner:
    def __init__(self, settings: Settings, diagnostics: ProviderDiagnostics | None = None) -> None:
        self.settings = settings
        self.diagnostics = diagnostics or ProviderDiagnostics(settings)

    def providers(self) -> list[ProviderSettings]:
        setup = ProvidersSetupStore(self.settings.providers_setup_path).load()
        return [item for item, _ in self.diagnostics.providers(setup)]

    def candidates(self) -> list[Candidate]:
        """Every model somebody measured or, for a gateway, authorized; whether it may answer is ``plan``'s decision."""
        profiles, nodes = _profiles(self.settings), _registrations(self.settings)
        found: list[Candidate] = []
        for item in self.providers():
            if item.kind == GATEWAY_KIND:
                prefix = f"{GATEWAY_KIND}/{item.provider_id}/"
                refs = {ref for node in nodes for ref in node.allowed_models if ref.startswith(prefix)}
                found += [Candidate(item, ref[len(prefix):].rsplit("@", 1)[0], ref) for ref in sorted(refs)]
            else:
                found += [Candidate(item, p.artifact.artifact_ref, p.artifact.model_ref) for p in profiles
                          if p.artifact.runtime_family == item.kind and self._may_serve(item, p.artifact.artifact_ref)]
        return found

    @staticmethod
    def _may_serve(item: ProviderSettings, model: str) -> bool:
        """An exclusive session serves one model; the others of its kind are not behind it."""
        if item.provider_id != SESSION_PROVIDER_ID:
            return True
        served = running_model()
        return served is not None and served.model == model

    def plan(self, candidate: Candidate, *, project_id: str, classification: DataClassification) -> CallPlan:
        """The call this candidate may make, or ``ExecutionBindingRefused`` with a closed code."""
        item = candidate.provider
        self._check_owner(item, project_id, classification)
        if item.kind == GATEWAY_KIND:
            return self._gateway_plan(candidate, project_id, classification)
        bound = self._bind(candidate, ExecutionIntent.TEXT_CHAT, project_id=project_id, classification=classification,
                           timeout_seconds=self.settings.chat_timeout_seconds)
        return CallPlan(item, bound.runtime_ref, bound.model_ref, bound.execution.context_window,
                        min(bound.execution.max_output_tokens, item.limits.max_output_tokens), classification,
                        bound=bound)

    def recheck(self, plan: CallPlan, *, project_id: str) -> None:
        """Whether this plan may still be used, asked right before a text leaves: a call can wait in a queue or for a
        retry while a person disables the provider, lowers its level or its limits, or takes an authorization back. Reads
        the present settings only and raises ``ExecutionBindingRefused``; what the runtime does is not looked at again."""
        candidate = self.find(plan.provider.provider_id, plan.model_ref)
        item = candidate.provider
        self._check_owner(item, project_id, plan.classification)
        window = plan.context_window
        if item.context_window is not None and item.context_window != plan.provider.context_window:
            window = min(window, item.context_window)
        if plan.bound is None:
            window = self._gateway_plan(candidate, project_id, plan.classification).context_window
        elif item.endpoint != plan.provider.endpoint:
            raise refuse(MODEL_NOT_OFFERED, (item.provider_id,))
        elif not any(_authorizes(node, plan.model_ref, project_id, plan.classification)
                     for node in _registrations(self.settings)):
            raise refuse(MODEL_NOT_AUTHORIZED, (item.provider_id,))
        if (plan.max_output_tokens > item.limits.max_output_tokens or plan.context_window > window
                or plan.provider.limits.max_concurrent_calls > item.limits.max_concurrent_calls):  # its place was given under that number
            raise refuse(MODEL_LIMITS_CHANGED, (item.provider_id,))

    @staticmethod
    def _check_owner(item: ProviderSettings, project_id: str, classification: DataClassification) -> None:
        if not item.enabled:
            raise refuse(PROVIDER_DISABLED, (item.provider_id,))
        if not item.admits_project(project_id):
            raise refuse(PROVIDER_PROJECT_NOT_IN_SCOPE, (item.provider_id,))
        if not item.max_classification.permits(classification):
            raise refuse(PROVIDER_CLASSIFICATION_NOT_ADMITTED, (item.provider_id,))

    def _bind(self, candidate: Candidate, intent: ExecutionIntent, *, project_id: str,
              classification: DataClassification, timeout_seconds: int) -> BoundExecution:
        item = candidate.provider
        if item.kind not in STREAMING_FAMILIES:
            raise refuse(MODEL_NOT_OFFERED, (item.kind,))
        if loopback_endpoint(item.endpoint or "") is None:  # the authorization says "on this computer only"
            raise refuse(MODEL_ENDPOINT_NOT_LOCAL, (item.provider_id,))
        if not _registrations(self.settings):
            raise refuse(MODEL_NOT_AUTHORIZED, (item.provider_id,))
        selection = selection_of(item, candidate.model, timeout_seconds=timeout_seconds, model_ref=candidate.model_ref)
        return resolve_bound_execution(self.settings, intent, project_id=project_id, selection=selection,
                                       classification=classification)

    def suitability_of(self, bound: BoundExecution, needed: Iterable[MeasuredCapability]) -> Suitability | None:
        """Where a bound model stands in the fixed order; None when its measurement is not registered any more."""
        profile = next((p for p in _profiles(self.settings) if p.profile_id == bound.profile_id), None)
        if profile is None:
            return None
        return suitability(profile, needed, provider_id=bound.selection.provider_id if bound.selection else "",
                           resident=bound.model_resident, free_gpu_mib=bound.free_gpu_mib)

    def _order(self, bound: BoundExecution) -> tuple[object, ...]:
        found = self.suitability_of(bound, (floor.capability for floor in INTENT_REQUIREMENTS[bound.intent].floors))
        return (True, bound.model_ref) if found is None else (False, *found.order)

    def local_bindings(self, intent: ExecutionIntent, *, project_id: str,
                       classification: DataClassification = REQUEST_CLASSIFICATION) -> list[BoundExecution]:
        """Every model on this computer that may do ``intent`` for the project now, the most suitable first."""
        found = []
        for candidate in self.candidates():
            if candidate.provider.kind == GATEWAY_KIND:
                continue
            try:
                self._check_owner(candidate.provider, project_id, classification)
                found.append(self._bind(candidate, intent, project_id=project_id, classification=classification,
                                        timeout_seconds=self.settings.local_inference_timeout_seconds))
            except ExecutionBindingRefused:
                continue
        return sorted(found, key=self._order)

    def _gateway_plan(self, candidate: Candidate, project_id: str, classification: DataClassification) -> CallPlan:
        item = candidate.provider
        try:
            contract = load_gateway_contract(item.contract_path or "")
        except ContractError:
            raise refuse(GATEWAY_CONTRACT_INVALID, (item.provider_id,)) from None
        # The reference is rebuilt from the contract as it is now, so an authorization of an older one does not apply.
        ref = gateway_model_ref(item.provider_id, candidate.model, contract)
        if ref != candidate.model_ref or not any(
                _authorizes(node, ref, project_id, classification) for node in _registrations(self.settings)):
            raise refuse(MODEL_NOT_AUTHORIZED, (item.provider_id,))
        backend = self.diagnostics.narrowed_gateway(item, contract)  # exactly the content that was authorized
        if (failure := backend.authorize(classification)) is not None:
            raise refuse(PROVIDER_CLASSIFICATION_NOT_ADMITTED, (failure.value,))
        window = min(contract.max_context_tokens, item.context_window or contract.max_context_tokens)
        return CallPlan(item, candidate.model, ref, window, min(GATEWAY_OUTPUT_TOKENS, item.limits.max_output_tokens),
                        classification, gateway=backend)

    def find(self, provider_id: str, model_ref: str) -> Candidate:
        found = next((c for c in self.candidates() if c.provider.provider_id == provider_id
                      and c.model_ref == model_ref), None)
        if found is None:
            raise refuse(MODEL_NOT_OFFERED)
        return found

    def options(self, *, project_id: str, classification: DataClassification) -> list[dict[str, Any]]:
        """Every candidate with its decision, usable ones first."""
        rows = [self._option(item, project_id, classification) for item in self.candidates()]
        return sorted(rows, key=lambda row: (not row["usable"], row["provider_id"], row["model"]))

    def _option(self, item: Candidate, project_id: str, classification: DataClassification) -> dict[str, Any]:
        base = {"provider_id": item.provider.provider_id, "provider_kind": item.provider.kind, "model": item.model,
                "provider_name": item.provider.display_name or item.provider.provider_id, "model_ref": item.model_ref}
        try:
            plan = self.plan(item, project_id=project_id, classification=classification)
        except ExecutionBindingRefused as exc:
            return {**base, "usable": False, "code": exc.refusal.code, "reasons": list(exc.refusal.reasons)}
        return {**base, **plan.view(), "usable": True, "code": None, "reasons": []}

    def fallbacks(self, failed: CallPlan, *, project_id: str) -> Iterable[CallPlan]:
        """Other models that are themselves authorized for the same project and classification, the most suitable
        first and gateways last. Nothing is relaxed."""
        local: list[CallPlan] = []
        gateways: list[CallPlan] = []
        for item in self.candidates():
            if (item.provider.provider_id, item.model_ref) == (failed.provider.provider_id, failed.model_ref):
                continue
            try:
                found = self.plan(item, project_id=project_id, classification=failed.classification)
            except ExecutionBindingRefused:
                continue
            (gateways if found.bound is None else local).append(found)
        return [*sorted(local, key=lambda plan: self._order(plan.bound) if plan.bound else ()), *gateways]
