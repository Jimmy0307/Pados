# SPDX-License-Identifier: AGPL-3.0-only
"""Product-loop provider selection over the existing PADOS Worker Router.

The Worker Router remains the single ranking authority. This module only
narrows its candidates to worker types that have a product-loop Maker adapter,
and applies an explicit operator preference (``PADOS_PRODUCT_LOOP_PROVIDER``).
Selection never authorizes work: the governed WorkContract, declared scope and
semantic CAS still decide what executes and what is accepted.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from pados.worker.router import select_worker
from pados.worker.schemas import CapabilityId, RiskLevel, WorkerSpec, WorkerType

# Worker types with a product-loop Maker adapter.
PRODUCT_LOOP_ADAPTERS: dict[WorkerType, str] = {
    WorkerType.CODEX_CLI: "PADOS_CODEX_CLI",
    WorkerType.CLAUDE_CODE: "PADOS_CLAUDE_CODE",
}
# AUTO never starts sending work to another cloud provider by itself: Claude Code is used only when selected.
AUTO_CANDIDATES = frozenset({WorkerType.CODEX_CLI})
# The owner's devices (``pados node``). A device is a worker of the local model class, so it is told by its id.
DEVICES = "COMPUTE_NODE"
DEVICE_PROVIDER_ID = "PADOS_LOCAL_INFERENCE"
_DEVICE_PREFIX = "device:"
PREFERENCES: dict[str, WorkerType | None] = {
    "AUTO": None,
    "CODEX": WorkerType.CODEX_CLI,
    "CLAUDE_CODE": WorkerType.CLAUDE_CODE,
    DEVICES: WorkerType.OLLAMA,
}


@dataclass(frozen=True)
class ProviderSelection:
    preference: str
    worker: WorkerSpec | None
    provider_id: str | None
    error_code: str | None
    explanation: str

    @property
    def selected(self) -> bool:
        return self.worker is not None and self.error_code is None

    def diagnostics(self) -> dict[str, str | None]:
        return {
            "preference": self.preference,
            "selected_worker_id": self.worker.worker_id if self.worker else None,
            "selected_worker_type": self.worker.worker_type.value if self.worker else None,
            "provider_id": self.provider_id,
            "error_code": self.error_code,
            "explanation": self.explanation,
        }


def _select_device(workers: Mapping[str, WorkerSpec]) -> ProviderSelection:
    found = {key: spec for key, spec in workers.items() if key.startswith(_DEVICE_PREFIX)}
    decision = select_worker(found, capability_id=CapabilityId.SUMMARIZE, risk_level=RiskLevel.LOW,
                             allowed_worker_types=frozenset({WorkerType.OLLAMA}))
    if decision.selected_worker_id is None:
        reasons = ", ".join(sorted({spec.reason for spec in found.values() if spec.reason})) or "no device is registered"
        return ProviderSelection(DEVICES, None, None, "PRODUCT_LOOP_PROVIDER_UNAVAILABLE", reasons)
    return ProviderSelection(DEVICES, found[decision.selected_worker_id], DEVICE_PROVIDER_ID, None, decision.explanation)


def select_product_loop_provider(preference: str, workers: Mapping[str, WorkerSpec]) -> ProviderSelection:
    normalized = (preference or "AUTO").strip().upper()
    if normalized not in PREFERENCES:
        return ProviderSelection(normalized, None, None, "PRODUCT_LOOP_PROVIDER_INVALID",
                                 f"unsupported preference; expected one of {sorted(PREFERENCES)}")
    if normalized == DEVICES:
        return _select_device(workers)
    pinned = PREFERENCES[normalized]
    if pinned is not None and pinned not in PRODUCT_LOOP_ADAPTERS:
        return ProviderSelection(normalized, None, None, "PRODUCT_LOOP_PROVIDER_ADAPTER_UNAVAILABLE",
                                 f"{pinned.value} has no product-loop Maker adapter")
    allowed = frozenset({pinned}) if pinned is not None else AUTO_CANDIDATES
    decision = select_worker(dict(workers), capability_id=CapabilityId.MODIFY_CODE,
                             risk_level=RiskLevel.LOW, allowed_worker_types=allowed)
    if decision.selected_worker_id is None:
        return ProviderSelection(normalized, None, None,
                                 "PRODUCT_LOOP_PROVIDER_UNAVAILABLE" if pinned else (decision.error_code or "PRODUCT_LOOP_PROVIDER_UNAVAILABLE"),
                                 decision.explanation)
    worker = workers[decision.selected_worker_id]
    return ProviderSelection(normalized, worker, PRODUCT_LOOP_ADAPTERS[worker.worker_type], None, decision.explanation)
