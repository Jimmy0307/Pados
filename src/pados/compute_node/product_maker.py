# SPDX-License-Identifier: AGPL-3.0-only
"""The Product Loop's Maker for ``PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE``: one declared file, made on a device.

The same question as for any other work decides (``permission.still_allowed``): the device's authorization, the
project's rule, the level of the work, and the run's approval, which must name the device in its last line
(``approval_notice``; ``pados node approval-line`` prints that line). This maker never looks for a model of this computer, so
an approval that allows a device only "if this computer has no ready model" does not cover it. It is asked before every send, while the device
works and before the file is written. There is no fallback to a cloud worker: the owner chose devices, and a device that
may not have the work or is not there ends the run with its reason.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pados.compute_node.approval_notice import approved_devices
from pados.compute_node.device_registry import devices, load_registry, registry_path
from pados.compute_node.dispatch import (
    DispatchStore,
    TrackedDispatch,
    new_dispatch,
    stable_request_id,
)
from pados.compute_node.failures import NotAllowed
from pados.compute_node.maker import (
    LocalComputeNodeMaker,
    batch_spec,
    contract_classification,
    failed_result,
)
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.permission import SendPermission, Standing
from pados.compute_node.provider import LocalInferenceProvider, NodeRoute
from pados.compute_node.registry import NodeRegistry
from pados.config import Settings
from pados.enterprise.classification import DataClassification, parse_classification
from pados.product_loop.device_approval import ApprovalReader, no_approval
from pados.product_loop.schemas import FailureClass, RuntimeResult, RuntimeStatus, WorkContract

TIMEOUT_SECONDS = 300.0
MAX_OUTPUT_TOKENS = 2048
POLL_SECONDS = 1.0  # each look also reads the permission again


class DeviceProductMaker:
    def __init__(self, approved_root: Path, *, settings: Settings, classification_source: Callable[[str], object],
                 approval_source: ApprovalReader = no_approval) -> None:
        self.approved_root = approved_root
        self.settings = settings
        self.classification_source = classification_source
        self.approval_source = approval_source

    def _level(self, scope_id: str) -> DataClassification:
        try:
            return parse_classification(self.classification_source(scope_id))
        except ValueError:
            return DataClassification.RESTRICTED  # above every device's ceiling

    def _permission(self, contract: WorkContract, floor: DataClassification) -> SendPermission:
        project = contract.intent.scope_id

        def standing() -> Standing:
            now = self.approval_source(contract.approval_ref, project)
            return Standing(contract_classification(contract, self._level(project)), approved_devices(now.summary),
                            now.refusal)

        batch = batch_spec(contract)
        return SendPermission(self.settings, project, contract_classification(contract, floor), standing,
                              capability=NodeCapability.LOCAL_INFERENCE if batch is None else batch[0],
                              unconditional=True)

    def _allowed(self, permission: SendPermission) -> NodeRegistry:
        """The devices that may have this work now; raises the reason of the last one when there is none."""
        registry = load_registry(registry_path(self.settings))
        allowed, reason = [], NotAllowed("DEVICE_NOT_REGISTERED")
        for node in devices(registry):
            try:
                permission.still_allowed(node.node_id)
                allowed.append(node)
            except NotAllowed as exc:
                reason = exc
        if not allowed:
            raise reason
        return registry.model_copy(update={"nodes": tuple(allowed)})

    def _maker(self, contract: WorkContract) -> LocalComputeNodeMaker:
        floor = self._level(contract.intent.scope_id)
        permission = self._permission(contract, floor)
        registry = self._allowed(permission)
        store = DispatchStore(registry.state_dir)

        def follow(route: NodeRoute, run_id: str, attempt: int) -> TrackedDispatch:
            node = route.registration
            return TrackedDispatch(store, new_dispatch(
                work_id=run_id, request_id=stable_request_id("PRODUCT_RUN", run_id, str(attempt), node.node_id),
                node_id=node.node_id, node_name=node.node_name or route.descriptor.node_name,
                model_id=route.model.model_id, project_id=contract.intent.scope_id, kind="PRODUCT_RUN",
                timeout_seconds=TIMEOUT_SECONDS))

        return LocalComputeNodeMaker(
            self.approved_root, LocalInferenceProvider(
                registry, poll_interval=POLL_SECONDS, reattach_seconds=registry.reattach_seconds,
                allowed=lambda node, model: permission.still_allowed(node.node_id, used=node, model_id=model)),
            classification_floor=floor, timeout_seconds=TIMEOUT_SECONDS, max_output_tokens=MAX_OUTPUT_TOKENS,
            follow=follow)

    def _make(self, contract: WorkContract, run_id: str, attempt: int) -> RuntimeResult:
        try:
            maker = self._maker(contract)
        except (NotAllowed, PermissionError) as exc:  # nothing was sent
            return failed_result(run_id, attempt, f"lcn-maker-{run_id}", datetime.now(UTC).isoformat(), str(exc),
                                 RuntimeStatus.BLOCKED, FailureClass.AUTHORITY_BLOCK, retryable=False)
        return asyncio.run(maker.make(contract, run_id=run_id, attempt=attempt))

    async def make(self, contract: WorkContract, *, run_id: str, attempt: int) -> RuntimeResult:
        """In a thread of its own: waiting for a device must not hold the server's event loop."""
        return await asyncio.to_thread(self._make, contract, run_id, attempt)
