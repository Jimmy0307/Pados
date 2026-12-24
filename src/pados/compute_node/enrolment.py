# SPDX-License-Identifier: AGPL-3.0-only
"""Add a device to this computer, authorize it for projects, take that away, remove it.

Three facts stay apart: a device that answers is not registered, a registered device is not authorized, and an
authorization names the projects and the exact models. ``pados node`` asks a person at a terminal before
``authorize_device``; nothing the device says can do it.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from pados.compute_node.credentials import NodeCredentialStore
from pados.compute_node.device_registry import (
    DeviceError,
    change_registry,
    device,
    load_registry,
    registry_path,
    with_node,
    without_node,
)
from pados.compute_node.manifest import IMPLEMENTED_CAPABILITIES, ModelAvailability, NodeDescriptor
from pados.compute_node.node_setup import JoinCode
from pados.compute_node.registry import NodeProber, NodeRegistration, NodeRegistry
from pados.compute_node.transport import TransportRefused, fetch_certificate
from pados.config import Settings
from pados.enterprise.classification import DataClassification, lowest

# A device is another computer. As for local models, INTERNAL is the highest level these commands grant.
HIGHEST_CLASSIFICATION = DataClassification.INTERNAL


def add_device(settings: Settings, code: JoinCode, *,
               fetch: Callable[..., str] = fetch_certificate) -> tuple[NodeRegistration, dict[str, Any]]:
    """Register the device of a join code and look at it once. It may do nothing until it is authorized."""
    url = httpx.URL(code.endpoint)
    try:
        certificate = fetch(url.host, url.port or 443, expected_fingerprint=code.fingerprint)
    except TransportRefused as exc:
        raise DeviceError(exc.code) from None
    path = registry_path(settings)
    registry = load_registry(path)
    if any(item.node_id == code.node_id for item in registry.nodes):
        raise DeviceError("DEVICE_ALREADY_REGISTERED")
    credentials = NodeCredentialStore(registry.state_dir)
    node = NodeRegistration(
        node_id=code.node_id, node_name=code.name, allow_overlay=code.overlay, endpoint=code.endpoint,
        auth_ref=credentials.save(code.node_id, code.credential), tls_certificate=certificate, authorized=False,
        max_classification=HIGHEST_CLASSIFICATION)

    def add(current: NodeRegistry) -> NodeRegistry:
        if any(item.node_id == code.node_id for item in current.nodes):
            raise DeviceError("DEVICE_ALREADY_REGISTERED")
        return with_node(current, node)

    updated = change_registry(path, add)
    return node, NodeProber(updated).probe(node)


def available_models(evidence: dict[str, Any]) -> tuple[str, ...]:
    """The models of a verified answer that are there now; none if the device did not prove who it is."""
    if not evidence.get("identity_verified") or not evidence.get("descriptor"):
        return ()
    descriptor = NodeDescriptor.model_validate(evidence["descriptor"])
    return tuple(item.model_id for item in descriptor.models if item.availability is ModelAvailability.AVAILABLE)


def check_device(settings: Settings, node_id: str) -> tuple[NodeRegistration, dict[str, Any]]:
    registry = load_registry(registry_path(settings))
    node = device(registry, node_id)
    return node, NodeProber(registry).probe(node)


def authorize_device(settings: Settings, node_id: str, *, projects: tuple[str, ...], models: tuple[str, ...],
                     evidence: dict[str, Any], ceiling: DataClassification = HIGHEST_CLASSIFICATION) -> NodeRegistration:
    """Allow exactly these models of the device for these projects. Replaces what it was allowed before."""
    offered = available_models(evidence)
    if evidence.get("node_id") != node_id or not offered:
        raise DeviceError("DEVICE_NOT_VERIFIED")
    if not projects or "*" in projects:
        raise DeviceError("PROJECT_ID_REQUIRED")
    if not models or set(models) - set(offered):
        raise DeviceError("MODEL_NOT_OFFERED_BY_DEVICE")
    descriptor = NodeDescriptor.model_validate(evidence["descriptor"])
    tasks = {task for item in descriptor.models if item.model_id in models for task in item.tasks}
    capabilities = tuple(item for item in descriptor.capabilities if item in tasks & IMPLEMENTED_CAPABILITIES)

    def allow(registry: NodeRegistry) -> NodeRegistry:
        return with_node(registry, device(registry, node_id).model_copy(update={
            "authorized": True, "project_ids": tuple(dict.fromkeys(projects)),
            "allowed_models": tuple(dict.fromkeys(models)), "allowed_capabilities": capabilities,
            "max_classification": lowest(ceiling, HIGHEST_CLASSIFICATION)}))

    path = registry_path(settings)
    updated = change_registry(path, allow)
    node = device(updated, node_id)
    NodeProber(updated).probe(node)  # so that the status shows the new authorization at once
    return node


def revoke_device(settings: Settings, node_id: str) -> NodeRegistration:
    """Take every authorization away. The device stays listed; the next piece of work is refused."""

    def deny(registry: NodeRegistry) -> NodeRegistry:
        return with_node(registry, device(registry, node_id).model_copy(update={
            "authorized": False, "project_ids": (), "allowed_models": (), "allowed_capabilities": ()}))

    return device(change_registry(registry_path(settings), deny), node_id)


def remove_device(settings: Settings, node_id: str) -> NodeRegistration:
    """Forget the device and its credential. Receipts of the work it did stay."""
    path = registry_path(settings)
    removed: list[NodeRegistration] = []

    def drop(registry: NodeRegistry) -> NodeRegistry:
        removed.append(device(registry, node_id))
        return without_node(registry, node_id)

    updated = change_registry(path, drop)
    NodeCredentialStore(updated.state_dir).remove(node_id)
    (updated.state_dir / "probes" / f"{node_id}.json").unlink(missing_ok=True)
    return removed[0]
