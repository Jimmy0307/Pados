# SPDX-License-Identifier: AGPL-3.0-only
"""Which authorized model on this computer to use for a kind of question, and why. A suggestion; the person chooses.

It joins what PADOS already knows and decides nothing: the measured execution binding says who may answer, the resource
planner says what fits into the memory that is free now, the measurements say how well each model did at this kind of
work, and the tier advice says whether the larger model of the exclusive mode, or a person's decision about a cloud
model, would be the better way. The same facts always give the same suggestion. A gateway is never suggested.
"""
from __future__ import annotations

import os
import platform
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from pados.capability.model import (
    CapabilityDescriptor,
    CapabilityFamily,
    Determinism,
    Modality,
    VerificationMethod,
)
from pados.config import Settings
from pados.connectivity.requirements import NetworkRequirement
from pados.connectivity.storage import read_json
from pados.enterprise.classification import DataClassification
from pados.exclusive_inference.inventory import Resources, resources
from pados.exclusive_inference.live import LARGE, SMALL, evaluation_file
from pados.exclusive_inference.tiers import Advice, Tier, Work, advise
from pados.local_intelligence.catalog_store import CatalogStoreError, ModelCatalogStore
from pados.providers.execution_binding import MODEL_CATALOG_STORE_INVALID, ExecutionBindingRefused, refuse
from pados.providers.selection import look_again
from pados.providers.setup import GATEWAY_KIND
from pados.resources.capability_profile import CapabilityFloor, CapabilityRequirement, MeasuredCapability
from pados.resources.hardware import (
    AcceleratorRuntime,
    GpuInfo,
    GpuVendor,
    HardwareProfile,
    NodeRole,
    OperatingSystem,
    parse_architecture,
)
from pados.resources.inventory import StaticResourceInventory
from pados.resources.models import ModelCatalog, ModelRole
from pados.resources.planning import PlanningTask, ResourcePlan, ResourcePlanner
from pados.runtime_plane.plan import CallPlan, ModelPlanner

NOW_SECONDS = 2.0  # "loaded" and "free" are said about now; the calls themselves share an observation for longer
SAFETY = 0.9  # as in the prompt: the count of a text's tokens is an estimate
_THIS = "this-computer"


@dataclass(frozen=True)
class Kind:
    capabilities: tuple[MeasuredCapability, ...]
    category: str  # of the quality tasks that the tier advice reads


KINDS: Mapping[str, Kind] = MappingProxyType({
    "QUESTION": Kind((MeasuredCapability.TEXT_GENERATION_ZH_TW, MeasuredCapability.TEXT_GENERATION_EN), "zh_tw_instruction"),
    "SUMMARY": Kind((MeasuredCapability.SUMMARIZATION,), "summarization"),
    "EXTRACTION": Kind((MeasuredCapability.INFORMATION_EXTRACTION,), "extraction"),
    "REASONING": Kind((MeasuredCapability.REASONING,), "reasoning"),
    "CODE": Kind((MeasuredCapability.CODE_GENERATION,), "code"),
})
_TEXT = CapabilityDescriptor(
    capability_id="LOCAL_TEXT", version="1", family=CapabilityFamily.MODEL_RUNTIME, operation="GENERATE_TEXT",
    input_contract="text.request/v1", output_contract="text.answer/v1", determinism=Determinism.PROBABILISTIC,
    modalities=(Modality.TEXT,), verification=(VerificationMethod.HUMAN_REVIEW,))


def _catalog(settings: Settings) -> ModelCatalog:
    path = settings.model_catalog_path.strip()
    if not path or not Path(path).exists():
        return ModelCatalog([])
    try:
        return ModelCatalogStore(Path(path)).load()
    except (CatalogStoreError, OSError, ValueError):
        raise refuse(MODEL_CATALOG_STORE_INVALID) from None


def free_hardware(now: Resources, at: datetime) -> HardwareProfile:
    """This computer with the memory that is free now, so that "fits" means now and not on an empty machine."""
    system = {"win32": OperatingSystem.WINDOWS, "darwin": OperatingSystem.MACOS}.get(sys.platform, OperatingSystem.LINUX)
    vram = now.vram_free_mib or 0
    return HardwareProfile(
        resource_id=_THIS, node_role=NodeRole.HOME_BASE, os=system, architecture=parse_architecture(platform.machine()),
        cpu_cores=min(512, os.cpu_count() or 1), ram_mb=now.ram_available_mib, vram_mb=vram,
        gpu=GpuInfo(vendor=GpuVendor.NVIDIA, label="NVIDIA GPU") if vram else None,
        runtimes=(AcceleratorRuntime.CPU, AcceleratorRuntime.CUDA) if vram else (AcceleratorRuntime.CPU,), observed_at=at)


def resource_plan(catalog: ModelCatalog, kind: Kind, level: DataClassification, now: Resources, at: datetime) -> ResourcePlan:
    task = PlanningTask(
        task_id="model-suggestion", capability=_TEXT, classification=level, network_policy=NetworkRequirement.LOCAL_ONLY,
        role=ModelRole.TEXT,
        capability_requirement=CapabilityRequirement(floors=tuple(CapabilityFloor(capability=c) for c in kind.capabilities)))
    return ResourcePlanner(StaticResourceInventory([free_hardware(now, at)], as_of=at), catalog).plan(task)


def _evaluation(tier: str) -> Mapping[str, Any] | None:
    try:
        document = read_json(evaluation_file(tier))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def tier_advice(kind: Kind, *, interactive: bool) -> Advice:
    """Advice from the stored evaluations. A file that can not be read counts as not measured."""
    work = Work(kind.category, interactive=interactive)
    try:
        return advise(work, small=_evaluation(SMALL), large=_evaluation(LARGE))
    except (ValueError, KeyError, TypeError, AttributeError):
        return Advice(Tier.ESCALATION_REQUEST, "EVALUATION_UNREADABLE")


def _beside(advice: Advice, considered: Sequence[Mapping[str, Any]]) -> Advice:
    """The quality tasks compare the small model with the large one of the exclusive mode. That nobody ran them does not mean
    that nothing is known: a model of this list can be measured for this kind of work by its own measurement."""
    if advice.reason == "NO_MEASURED_LOCAL_MODEL" and any(row["success_floor"] is not None for row in considered):
        return Advice(Tier.SMALL_MODEL, "MEASURED_NOT_COMPARED")
    return advice


def _reasons(plan: CallPlan, floor: float | None, places: frozenset[AcceleratorRuntime | None], needed: int,
             room: int) -> list[str]:
    assert plan.bound is not None
    found = ["LOADED_ALREADY"] if plan.bound.model_resident else ["FITS_FREE_GPU_MEMORY"] if places - {AcceleratorRuntime.CPU} \
        else ["FITS_FREE_MEMORY_ONLY"] if places else ["DOES_NOT_FIT_NOW"]
    found.append("NOT_MEASURED_FOR_THIS" if floor is None else "MEASURED_FOR_THIS")
    if needed > room:
        found.append("WINDOW_TOO_SMALL")
    return found


def _resource_reasons(plan: ResourcePlan, model_ref: str) -> list[str]:
    """The planner's codes for every way of running the model that is not possible now."""
    codes = [code for item in plan.excluded_models if item.model_id == model_ref for code in item.reasons]
    codes += [code for item in plan.infeasible if item.model_id == model_ref for code in item.reasons]
    return sorted(set(codes))


class ModelSuggester:
    def __init__(self, settings: Settings, planner: ModelPlanner, *, observe: Callable[[], Resources] = resources,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.settings, self.planner, self._observe, self._clock = settings, planner, observe, clock

    def suggest(self, *, project_id: str, classification: DataClassification, task: str, context_tokens: int,
                interactive: bool = True) -> dict[str, Any]:
        look_again(NOW_SECONDS)
        kind, now = KINDS[task], self._observe()
        plan = resource_plan(_catalog(self.settings), kind, classification, now, self._clock())
        rows, refused = [], []
        for candidate in self.planner.candidates():
            if candidate.provider.kind == GATEWAY_KIND:
                continue
            name = {"provider_id": candidate.provider.provider_id, "model": candidate.model, "model_ref": candidate.model_ref}
            try:
                found = self.planner.plan(candidate, project_id=project_id, classification=classification)
            except ExecutionBindingRefused as exc:
                refused.append({**name, "code": exc.refusal.code})
                continue
            assert found.bound is not None
            place = self.planner.suitability_of(found.bound, kind.capabilities)
            if place is None:
                continue
            places = frozenset(item.runtime for item in plan.feasible if item.model_id == candidate.model_ref)
            room = int(found.context_window * SAFETY) - found.max_output_tokens
            rows.append((context_tokens > room or place.success_floor is None, place.order, {
                **name, "success_floor": place.success_floor, "first_token_seconds": place.first_token_seconds,
                "loaded": place.resident, "fits_free_memory": bool(places), "context_room": room, "memory_basis": place.memory_basis,
                "reasons": _reasons(found, place.success_floor, places, context_tokens, room),
                "resource_reasons": _resource_reasons(plan, candidate.model_ref)}))
        ordered = sorted(rows, key=lambda row: row[:2])
        best = ordered[0][2] if ordered and not ordered[0][0] else None
        considered = [row[2] for row in ordered]
        return {"task": task, "context_tokens": context_tokens, "suggested": best, "considered": considered,
                "refused": refused, "resources": now.as_dict(), "resource_plan": plan.plan_hash, "authority": "NONE",
                "advice": asdict(_beside(tier_advice(kind, interactive=interactive), considered))}
