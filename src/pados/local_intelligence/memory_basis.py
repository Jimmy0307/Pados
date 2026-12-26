# SPDX-License-Identifier: AGPL-3.0-only
"""What kind of number the memory figure of a measured model is, and where the model ran.

Profiles measured before benchmark 1.2.0 hold the use of the WHOLE card: programs of other people are in it, and a model
on the processor was booked on the card. They stay readable and keep their ids. They carry none of the codes below, which
is how they are recognised, and every place that shows one says that it should be measured again.
"""
from __future__ import annotations

from pados.local_intelligence.memory_phase import OF_THE_PROCESS, PROCESSOR, SESSION, STEADY_MIB, ModelMemory
from pados.resources.capability_profile import CapabilityConstraint, ModelCapabilityProfile, ResourceHeadroom
from pados.resources.hardware import AcceleratorRuntime

OWN, RANGE, ON_PROCESSOR, WHOLE_CARD = "OWN_MEMORY", "OWN_MEMORY_RANGE", "PROCESSOR_ONLY", "WHOLE_CARD"
_DIFFERENCE, _PROCESS, _SESSION = "GPU_MEMORY_FROM_DIFFERENCE", "GPU_MEMORY_FROM_PROCESS", "GPU_MEMORY_FROM_SESSION"
_MOVED, _PROCESSOR = "GPU_MEMORY_BASE_MOVED", "RUNS_ON_PROCESSOR"


def constraints_of(memory: ModelMemory) -> tuple[CapabilityConstraint, ...]:
    if memory.place == PROCESSOR:
        return (CapabilityConstraint(code=_PROCESSOR, value=float(memory.reported_mib), unit="MiB",
                                     note="main memory as the runtime reports it, nothing of the model was on a GPU"),)
    code = {OF_THE_PROCESS: _PROCESS, SESSION: _SESSION}.get(memory.basis, _DIFFERENCE)
    found = [CapabilityConstraint(code=code, value=float(memory.reported_card_mib), unit="MiB", note=(
        "value: lower end, as the runtime reports it. The footprint is the upper end, derived from the whole GPU "
        "with the model less without it"))]
    if memory.partly:
        found.append(CapabilityConstraint(code="GPU_PARTIAL_OFFLOAD", unit="gpu_fraction",
                                          value=round(memory.reported_card_mib / memory.reported_mib, 4),
                                          note="a part of the model ran on the processor"))
    if memory.spread_mib > STEADY_MIB:
        found.append(CapabilityConstraint(code=_MOVED, value=float(memory.spread_mib), unit="MiB",
                                          note="other programs changed the GPU by this much, the footprint may be too high"))
    return tuple(found)


def memory_basis(profile: ModelCapabilityProfile) -> str:
    codes = {item.code for item in profile.constraints}
    if _PROCESSOR in codes:
        return ON_PROCESSOR
    if _MOVED in codes:
        return RANGE
    return OWN if codes & {_DIFFERENCE, _PROCESS, _SESSION} else WHOLE_CARD


def memory_view(profile: ModelCapabilityProfile) -> dict[str, object]:
    """For a list of models: the figure, what kind of number it is, and whether to measure again."""
    basis = memory_basis(profile)
    lower = next((item.value for item in profile.constraints if item.code in {_DIFFERENCE, _PROCESS, _SESSION}), None)
    mib = profile.footprint.resident_size_mib if basis == ON_PROCESSOR else profile.footprint.gpu_memory_mib
    return {"mib": mib, "basis": basis, "at_least_mib": None if lower is None else int(lower),
            "measure_again": basis == WHOLE_CARD}


def on_processor(profile: ModelCapabilityProfile) -> bool:
    return profile.binding.accelerator is AcceleratorRuntime.CPU


def headroom_of(profile: ModelCapabilityProfile, headroom: ResourceHeadroom | None) -> ResourceHeadroom | None:
    """The memory in which this profile was measured to run. ``assess`` compares the need with free GPU memory first; a
    model that runs on the processor needs free main memory, and a full card is no reason to refuse it."""
    if headroom is None or not on_processor(profile):
        return headroom
    return headroom.model_copy(update={"free_gpu_memory_mib": min(headroom.available_ram_mib, 1_048_576),
                                       "available_ram_mib": 0})
