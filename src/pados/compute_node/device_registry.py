# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's list of devices (registered compute nodes): where it lies and how it is changed.

One document, shared with the authorizations of local models. Those entries are not devices and are left out here.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pados.compute_node.registry import LOCAL_MODEL_AUTH_REF, NodeRegistration, NodeRegistry
from pados.config import Settings
from pados.connectivity.storage import atomic_write_json, store_lock


class DeviceError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def owner_directory(settings: Settings) -> Path:
    """The folder of the provider setup: it is the owner's in a checkout and in an installation."""
    return Path(settings.providers_setup_path).parent


def registry_path(settings: Settings) -> Path:
    return Path(settings.compute_nodes_config.strip() or owner_directory(settings) / "compute-nodes.json").resolve()


def load_registry(path: Path) -> NodeRegistry:
    return NodeRegistry.load(path) if path.is_file() else NodeRegistry(state_dir=path.parent / "pados-node-state")


def change_registry(path: Path, change: Callable[[NodeRegistry], NodeRegistry]) -> NodeRegistry:
    path.parent.mkdir(parents=True, exist_ok=True)
    with store_lock(path):
        updated = NodeRegistry.model_validate(change(load_registry(path)).model_dump(mode="json"))
        atomic_write_json(path, updated.model_dump(mode="json"))
    return updated


def with_node(registry: NodeRegistry, node: NodeRegistration) -> NodeRegistry:
    others = tuple(item for item in registry.nodes if item.node_id != node.node_id)
    return registry.model_copy(update={"nodes": (*others, node)})


def without_node(registry: NodeRegistry, node_id: str) -> NodeRegistry:
    return registry.model_copy(update={"nodes": tuple(item for item in registry.nodes if item.node_id != node_id)})


def devices(registry: NodeRegistry) -> tuple[NodeRegistration, ...]:
    return tuple(item for item in registry.nodes if item.auth_ref != LOCAL_MODEL_AUTH_REF)


def device(registry: NodeRegistry, node_id: str) -> NodeRegistration:
    found = next((item for item in devices(registry) if item.node_id == node_id), None)
    if found is None:
        raise DeviceError("DEVICE_NOT_REGISTERED")
    return found


def devices_only(registry: NodeRegistry, node_id: str | None = None) -> NodeRegistry:
    """The registry as the device layer may use it; with ``node_id``, that device alone."""
    kept = tuple(item for item in devices(registry) if node_id is None or item.node_id == node_id)
    return registry.model_copy(update={"nodes": kept})
