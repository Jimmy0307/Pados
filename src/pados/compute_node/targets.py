# SPDX-License-Identifier: AGPL-3.0-only
"""Where model work may run: this computer or a device, and why.

A device is a candidate only if the owner authorized it for the project, it answered recently, proved who it is, and
offers an authorized model. Which candidate comes first is the owner's rule, per project or for one piece of work:

* ``LOCAL_FIRST`` (default): this computer; a device only when this computer has no ready model for the project.
* ``DEVICE_FIRST``: a device; this computer when no device is ready.
* ``DEVICE_ONLY``: the named device or nothing.
* ``LOCAL_ONLY``: never a device.

Among devices the least busy one comes first, then the lower id, so the same situation always gives the same choice.
The Worker Router still selects; this module only says which candidates it sees and in which order.
"""
from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pados.compute_node.approval_notice import (
    NO_PICTURES,
    NOT_COVERED,
    ApprovedDevices,
    TargetMode,
    notice,
)
from pados.compute_node.device_registry import devices, load_registry, registry_path
from pados.compute_node.manifest import ModelAvailability, NodeCapability, NodeDescriptor, NodeState
from pados.compute_node.parallel import each_apart
from pados.compute_node.registry import NodeProber, NodeRegistration, NodeRegistry, load_probe
from pados.compute_node.visibility import probe_age
from pados.config import Settings
from pados.connectivity.storage import atomic_write_json, read_json, store_lock
from pados.enterprise.classification import DataClassification, lowest
from pados.worker.schemas import CapabilityId, RiskLevel, WorkerAvailability, WorkerSpec, WorkerType

DEVICE_WORKER = "device:"
# The model work a device can do: one bounded text answer. Nothing that changes files or runs commands.
DEVICE_CAPABILITIES = (CapabilityId.SUMMARIZE,)
MAX_REQUEST_RULES = 500
_READS, _PAUSE_SECONDS = 3, 0.02


@dataclass(frozen=True)
class TargetRule:
    mode: TargetMode = TargetMode.LOCAL_FIRST
    node_id: str | None = None

    def __post_init__(self) -> None:
        if (self.mode is TargetMode.DEVICE_ONLY) != (self.node_id is not None):
            raise ValueError("DEVICE_RULE_INVALID")


def _rule(value: object) -> TargetRule | None:
    if not isinstance(value, dict):
        return None
    try:
        return TargetRule(TargetMode(str(value.get("mode"))), value.get("node_id"))
    except ValueError:
        return None


class RuleStore:
    """The owner's rules. An unreadable rule never opens a device: it reads as ``LOCAL_ONLY``."""

    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir / "routing.json"

    def _document(self) -> dict[str, dict[str, Any]]:
        value = None
        for left in reversed(range(_READS)):
            if not self.path.exists():
                return {"projects": {}, "requests": {}}
            value = read_json(self.path)
            if value is not None or not left:
                break
            time.sleep(_PAUSE_SECONDS)  # replaced at this moment: on Windows it cannot be opened for an instant
        if not isinstance(value, dict) or not all(isinstance(value.get(key), dict) for key in ("projects", "requests")):
            raise ValueError("DEVICE_RULES_UNREADABLE")
        return value

    def rule(self, project_id: str, request_id: str | None = None) -> TargetRule:
        try:
            document = self._document()
        except ValueError:
            return TargetRule(TargetMode.LOCAL_ONLY)
        for group, key in (("requests", request_id), ("projects", project_id)):
            if key is not None and key in document[group]:
                return _rule(document[group][key]) or TargetRule(TargetMode.LOCAL_ONLY)
        return TargetRule()

    def set(self, group: str, key: str, rule: TargetRule | None) -> None:
        with store_lock(self.path):
            document = self._document()
            entries = {name: value for name, value in document[group].items() if name != key}
            if rule is not None:
                entries[key] = {"mode": rule.mode.value, "node_id": rule.node_id}
            if group == "requests":
                entries = dict(list(entries.items())[-MAX_REQUEST_RULES:])
            atomic_write_json(self.path, {**document, group: entries})


def why_not(node: NodeRegistration, project_id: str | None,
            capability: NodeCapability = NodeCapability.LOCAL_INFERENCE) -> str | None:
    if not node.authorized:
        return "DEVICE_NOT_AUTHORIZED"
    if project_id is not None and not node.admits_project(project_id):
        return "DEVICE_NOT_AUTHORIZED_FOR_PROJECT"
    if capability not in node.allowed_capabilities:
        return "DEVICE_CAPABILITY_NOT_AUTHORIZED"
    return None


def _why_not_now(node: NodeRegistration, evidence: Mapping[str, Any], max_age: float,
                 classification: DataClassification | None) -> str | None:
    if probe_age(evidence.get("probed_at")) > max_age:
        return "DEVICE_NOT_CHECKED_RECENTLY"
    if evidence.get("state") != NodeState.ONLINE.value or not evidence.get("descriptor"):
        return f"DEVICE_{evidence.get('state', 'UNKNOWN')}"
    descriptor = NodeDescriptor.model_validate(evidence["descriptor"])
    level = lowest(node.max_classification, descriptor.privacy_class)
    if classification is not None and not level.permits(classification):
        return "DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION"
    ready = any(item.model_id in node.allowed_models and item.availability is ModelAvailability.AVAILABLE
                and NodeCapability.LOCAL_INFERENCE in item.tasks for item in descriptor.models)
    return None if ready else "DEVICE_HAS_NO_AUTHORIZED_MODEL_READY"


def _load(evidence: Mapping[str, Any]) -> int:
    load = (evidence.get("descriptor") or {}).get("current_load") or {}
    return int(load.get("running", 0)) + int(load.get("queued", 0))


def _spec(node: NodeRegistration, reason: str | None) -> WorkerSpec:
    return WorkerSpec(
        worker_id=DEVICE_WORKER + node.node_id, worker_type=WorkerType.OLLAMA,
        display_name=node.node_name or node.node_id, version="device",
        availability=WorkerAvailability.UNAVAILABLE if reason else WorkerAvailability.AVAILABLE,
        capabilities=list(DEVICE_CAPABILITIES), risk_ceiling=RiskLevel.LOW, supports_structured_output=False,
        supports_file_changes=False, supports_tool_calls=False, supports_streaming=False, max_context_tokens=8192,
        default_timeout_seconds=60, reason=reason or "")


def _registry(settings: Settings) -> NodeRegistry | None:
    path = registry_path(settings)
    try:
        return load_registry(path) if path.is_file() else None
    except (OSError, ValueError, ValidationError):
        return None  # an unreadable list authorizes nothing; the devices page and the doctor report it


def device_workers(settings: Settings, *, project_id: str | None, request_id: str | None = None,
                   classification: DataClassification | None = None) -> dict[str, WorkerSpec]:
    """The devices as candidates of the Worker Router, in order, from their last answers. Asks no device."""
    registry = _registry(settings)
    if registry is None:
        return {}
    rule = RuleStore(registry.state_dir).rule(project_id, request_id) if project_id else TargetRule()
    found: list[tuple[int, NodeRegistration, str | None]] = []
    for node in devices(registry):
        reason = why_not(node, project_id)
        if rule.mode is TargetMode.LOCAL_ONLY or (rule.node_id is not None and rule.node_id != node.node_id):
            reason = reason or "EXCLUDED_BY_YOUR_RULE"
        evidence: Mapping[str, Any] = load_probe(registry.state_dir, node.node_id) or {}
        reason = reason or _why_not_now(node, evidence, registry.probe_max_age_seconds, classification)
        found.append((_load(evidence), node, reason))
    found.sort(key=lambda item: (item[0], item[1].node_id))
    return {DEVICE_WORKER + node.node_id: _spec(node, reason) for _, node, reason in found}


def approval_notice(settings: Settings, *, project_id: str, request_id: str | None,
                    classification: DataClassification, unconditional: bool = False) -> str:
    """The devices the owner's rule allows for this work now, in words for its approval. Whether a device answers at
    this moment does not matter: it may do so when the work starts. ``unconditional`` is for work that goes to a device
    in any case, so the text says that and nothing about this computer."""
    registry = _registry(settings)
    if registry is None:
        return ""
    rule = RuleStore(registry.state_dir).rule(project_id, request_id)
    allowed = [node for node in devices(registry) if why_not(node, project_id) is None
               and rule.node_id in {None, node.node_id} and node.max_classification.permits(classification)]
    mode = TargetMode.DEVICE_ONLY if unconditional and rule.mode is not TargetMode.LOCAL_ONLY else rule.mode
    return notice(mode, sorted(allowed, key=lambda node: node.node_id))


def _covered(workers: Mapping[str, WorkerSpec], registry: NodeRegistry, approved: ApprovedDevices,
             local_ready: bool) -> dict[str, WorkerSpec]:
    """The devices with the ones the approval does not cover shown as not available, and why."""
    covered = {DEVICE_WORKER + node.node_id for node in registry.nodes if approved.covers(node, local_ready=local_ready)}
    return {key: spec if spec.reason or key in covered
            else spec.model_copy(update={"availability": WorkerAvailability.UNAVAILABLE, "reason": NOT_COVERED})
            for key, spec in workers.items()}


def _refused(workers: Mapping[str, WorkerSpec], reason: str) -> dict[str, WorkerSpec]:
    return {key: spec.model_copy(update={"availability": WorkerAvailability.UNAVAILABLE, "reason": reason})
            for key, spec in workers.items()}


def refresh_devices(settings: object) -> None:
    """Ask the authorized devices whose last answer is old, all at the same time.

    Call it before a database transaction begins: a slow device must not hold a lock. Routing itself asks nobody.
    A caller with settings of another kind has no list of devices (as in ``worker.device_jobs.candidates``)."""
    registry = _registry(settings) if isinstance(settings, Settings) else None
    if registry is None:
        return
    prober = NodeProber(registry)
    old = [node for node in devices(registry) if why_not(node, None) is None and probe_age(
        (load_probe(registry.state_dir, node.node_id) or {}).get("probed_at")) > registry.probe_max_age_seconds]
    each_apart(old, lambda node: prober.probe(node))


@dataclass(frozen=True)
class Arranged:
    workers: dict[str, WorkerSpec]
    explanation: str


_WHY = {TargetMode.LOCAL_FIRST: "this computer first, a device only when it has no ready model",
        TargetMode.DEVICE_FIRST: "a device first, this computer when no device is ready",
        TargetMode.DEVICE_ONLY: "only the chosen device", TargetMode.LOCAL_ONLY: "only this computer"}


def routed_mode(explanation: str) -> TargetMode | None:
    """The rule under which a job was routed, from the explanation ``arrange`` wrote for it."""
    found = re.search(r"Rule (LOCAL_FIRST|DEVICE_FIRST|DEVICE_ONLY|LOCAL_ONLY): ", explanation)
    return None if found is None else TargetMode(found[1])


def arrange(workers: Mapping[str, WorkerSpec], settings: Settings, *, project_id: str, request_id: str,
            classification: DataClassification, approved: ApprovedDevices, pictures: bool) -> Arranged:
    """The candidates for one piece of work in the order of the owner's rule, as far as its approval covers them.
    Without devices nothing changes. Work with ``pictures`` never goes to a device, whatever the rule says."""
    others = {key: spec for key, spec in workers.items() if not key.startswith(DEVICE_WORKER)}
    registry = _registry(settings)
    if registry is None or not devices(registry):
        return Arranged(others, "")
    mode = RuleStore(registry.state_dir).rule(project_id, request_id).mode
    local = {key: spec for key, spec in others.items() if spec.worker_type is WorkerType.OLLAMA}
    local_ready = any(spec.availability is WorkerAvailability.AVAILABLE for spec in local.values())
    if mode is TargetMode.LOCAL_ONLY or (mode is TargetMode.LOCAL_FIRST and local_ready):
        return Arranged(others, f"Rule {mode.value}: {_WHY[mode]}.")
    known = device_workers(settings, project_id=project_id, request_id=request_id, classification=classification)
    found = _refused(known, NO_PICTURES) if pictures else _covered(known, registry, approved, local_ready)
    rest = {key: spec for key, spec in others.items() if key not in local}
    if mode is TargetMode.DEVICE_ONLY:
        ordered = {**rest, **found}
    else:
        ordered = {**rest, **found, **local} if mode is TargetMode.DEVICE_FIRST else {**rest, **local, **found}
    skipped = [f"{spec.display_name}: {spec.reason}" for spec in found.values() if spec.reason][:5]
    return Arranged(ordered, f"Rule {mode.value}: {_WHY[mode]}. Classification {classification.value}."
                    + (f" Not used: {'; '.join(skipped)}." if skipped else ""))
