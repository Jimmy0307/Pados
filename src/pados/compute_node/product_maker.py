# SPDX-License-Identifier: AGPL-3.0-only
"""The Product Loop's Maker for ``PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE``: one declared file, made on a device.

The device list is read again for every run, so an authorization taken away counts at once. The project's recorded
level is the floor of what the run is classified as; an unknown one is refused. There is no fallback to a cloud
worker: the owner chose devices, and a device that is not there fails the run with its reason.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from pados.compute_node.device_registry import devices_only, load_registry, registry_path
from pados.compute_node.dispatch import DispatchStore, TrackedDispatch, new_dispatch, stable_request_id
from pados.compute_node.maker import LocalComputeNodeMaker
from pados.compute_node.provider import LocalInferenceProvider, NodeRoute
from pados.config import Settings
from pados.enterprise.classification import DataClassification, parse_classification
from pados.product_loop.schemas import RuntimeResult, WorkContract

TIMEOUT_SECONDS = 300.0
MAX_OUTPUT_TOKENS = 2048


class DeviceProductMaker:
    def __init__(self, approved_root: Path, *, settings: Settings,
                 classification_source: Callable[[str], object]) -> None:
        self.approved_root = approved_root
        self.settings = settings
        self.classification_source = classification_source

    def _level(self, scope_id: str) -> DataClassification:
        try:
            return parse_classification(self.classification_source(scope_id))
        except ValueError:
            return DataClassification.RESTRICTED  # above every device's ceiling: refused by the routing itself

    def _maker(self, contract: WorkContract) -> LocalComputeNodeMaker:
        registry = devices_only(load_registry(registry_path(self.settings)))
        store = DispatchStore(registry.state_dir)

        def follow(route: NodeRoute, run_id: str, attempt: int) -> TrackedDispatch:
            node = route.registration
            return TrackedDispatch(store, new_dispatch(
                work_id=run_id, request_id=stable_request_id("PRODUCT_RUN", run_id, str(attempt), node.node_id),
                node_id=node.node_id, node_name=node.node_name or route.descriptor.node_name,
                model_id=route.model.model_id, project_id=contract.intent.scope_id, kind="PRODUCT_RUN",
                timeout_seconds=TIMEOUT_SECONDS))

        return LocalComputeNodeMaker(
            self.approved_root, LocalInferenceProvider(registry, poll_interval=0.5,
                                                       reattach_seconds=registry.reattach_seconds),
            classification_floor=self._level(contract.intent.scope_id), timeout_seconds=TIMEOUT_SECONDS,
            max_output_tokens=MAX_OUTPUT_TOKENS, follow=follow)

    async def make(self, contract: WorkContract, *, run_id: str, attempt: int) -> RuntimeResult:
        """In a thread of its own: waiting for a device must not hold the server's event loop."""
        return await asyncio.to_thread(
            lambda: asyncio.run(self._maker(contract).make(contract, run_id=run_id, attempt=attempt)))
