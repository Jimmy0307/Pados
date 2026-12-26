# SPDX-License-Identifier: AGPL-3.0-only
"""How well a measured model suits a piece of work: one fixed order, from measurements only, without a mixed score.

1. it answers without loading, or its measured memory need fits into the free memory of the GPU;
2. the lowest measured success rate over the capabilities the work needs (the Wilson lower bound), higher first;
3. it is loaded already;
4. the measured time to the first token, shorter first;
5. the names, so that equal models always come in the same order.

An order is no permission. Who may be in the list is decided before, by the measured execution binding.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from pados.local_intelligence.memory_basis import OWN, memory_basis, on_processor
from pados.resources.capability_profile import MeasuredCapability, ModelCapabilityProfile


@dataclass(frozen=True)
class Suitability:
    fits_gpu: bool
    success_floor: float | None  # None: a capability was not measured
    resident: bool
    first_token_seconds: float | None
    name: tuple[str, str]
    memory_basis: str = OWN  # what kind of number the measured memory is

    @property
    def order(self) -> tuple[bool, float, bool, float, tuple[str, str]]:
        return (not (self.fits_gpu or self.resident), -(self.success_floor or 0.0), not self.resident,
                self.first_token_seconds if self.first_token_seconds is not None else float("inf"), self.name)


def success_floor(profile: ModelCapabilityProfile, needed: Iterable[MeasuredCapability]) -> float | None:
    """The weakest measured lower bound. None when one of the capabilities was not measured."""
    lowest = 1.0
    for capability in needed:
        found = profile.observations_of(capability)
        if not found or any(item.success_lower_bound is None for item in found):
            return None
        lowest = min(lowest, *(item.success_lower_bound or 0.0 for item in found))
    return lowest


def suitability(profile: ModelCapabilityProfile, needed: Iterable[MeasuredCapability], *, provider_id: str,
                resident: bool, free_gpu_mib: int | None) -> Suitability:
    need = max(profile.footprint.gpu_memory_mib, profile.footprint.resident_size_mib)
    return Suitability(fits_gpu=not on_processor(profile) and free_gpu_mib is not None and need <= free_gpu_mib,
                       success_floor=success_floor(profile, needed), resident=resident,
                       first_token_seconds=profile.observation(MeasuredCapability.WARM_LATENCY).stat("p90"),
                       name=(provider_id, profile.artifact.model_ref), memory_basis=memory_basis(profile))
