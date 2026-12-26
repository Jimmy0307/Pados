# SPDX-License-Identifier: AGPL-3.0-only
"""The memory of one model on a card that others use too. The figures of the first test are from three real rounds."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from pados.local_intelligence.memory_basis import (
    ON_PROCESSOR,
    OWN,
    RANGE,
    WHOLE_CARD,
    constraints_of,
    headroom_of,
    memory_basis,
    memory_view,
)
from pados.local_intelligence.memory_phase import (
    CARD,
    PROCESSOR,
    MemoryPhase,
    ModelMemory,
    ModelUsed,
    base_context,
    derived,
    of_a_process,
    read_record,
)
from pados.resources.capability_profile import (
    CandidateState,
    CapabilityFloor,
    CapabilityRequirement,
    MeasuredCapability,
    ModelCapabilityProfile,
    ResourceFootprint,
    ResourceHeadroom,
    assess,
)
from pados.resources.hardware import AcceleratorRuntime
from tests.resources.capability_profile_support import make_profile

MIB = 2**20
REPORTED = 3365


@pytest.mark.parametrize(("without", "loaded"), [(1162, 5455), (2068, 6361), (0, 4294)])
def test_three_rounds_with_other_programs_give_the_same_model(without: int, loaded: int) -> None:
    found = derived(16384, before=without, loaded=loaded, after=without, reported=REPORTED, reported_card=REPORTED)
    assert found.refusal is None and found.spread_mib == 0 and abs(found.card_mib - 4294) <= 1


def test_a_base_that_moved_is_said_and_the_upper_end_is_used() -> None:
    found = derived(8192, before=1000, loaded=5400, after=1300, reported=REPORTED, reported_card=REPORTED)
    assert (found.card_mib, found.spread_mib, found.refusal) == (4400, 300, None)
    assert [item.code for item in constraints_of(found)] == ["GPU_MEMORY_FROM_DIFFERENCE", "GPU_MEMORY_BASE_MOVED"]


@pytest.mark.parametrize(("before", "loaded", "after"), [(500, 4900, 3000), (5000, 6000, 5000)])
def test_a_figure_that_can_not_be_of_this_model_is_refused(before: int, loaded: int, after: int) -> None:
    assert derived(8192, before=before, loaded=loaded, after=after, reported=REPORTED,
                   reported_card=REPORTED).refusal == "GPU_MEMORY_BASE_MOVED"


def test_a_model_on_the_processor_has_no_share_of_a_busy_card() -> None:
    found = derived(8192, before=344, loaded=344, after=344, reported=700, reported_card=0)
    assert (found.place, found.card_mib, found.reported_mib) == (PROCESSOR, 0, 700)


def test_without_a_reading_of_the_card_nothing_is_guessed() -> None:
    assert derived(8192, before=None, loaded=None, after=None, reported=700,
                   reported_card=700).refusal == "GPU_MEMORY_NOT_MEASURED"


@dataclass
class Card:
    """A runtime with one model on a card where ``others`` lists what the rest holds, reading after reading."""

    others: list[int]
    own: int = 4000
    gone_after: int = 0  # readings for which the memory stays taken after the unload
    loaded: bool = False
    lag: int = 0
    loads: int = 0
    asked: list[str] = field(default_factory=list)

    def get(self, _path: str) -> dict[str, Any]:
        return {"models": [{"name": "m", "size": 3500 * MIB, "size_vram": 3500 * MIB}] if self.loaded else []}

    def unload(self, _model: str) -> None:
        self.lag, self.loaded = self.gone_after if self.loaded else 0, False

    def load(self, _context: int) -> None:
        self.loaded, self.loads = True, self.loads + 1

    def use(self) -> int:
        rest = self.others.pop(0) if len(self.others) > 1 else self.others[0]
        if not self.loaded and self.lag:
            self.lag -= 1
            return rest + self.own
        return rest + (self.own if self.loaded else 0)

    def run(self) -> ModelMemory:
        return MemoryPhase(self, "m", load=self.load, card=self.use, sleep=lambda _: None).run(8192)


def test_a_steady_card_needs_one_cycle_and_waits_until_the_memory_is_back() -> None:
    card = Card([900], gone_after=1)
    found = card.run()
    assert (found.card_mib, found.spread_mib, card.loads) == (4000, 0, 1)


def test_a_card_that_moves_is_tried_again_and_the_quietest_cycle_counts() -> None:
    card = Card([900, 900, 900, 1200, 1200, 1200, 1200])  # another program takes 300 MiB during the first cycle
    found = card.run()
    assert (found.card_mib, found.spread_mib, card.loads) == (4000, 0, 2)


def test_a_model_that_comes_back_by_itself_is_used_by_somebody_else() -> None:
    card = Card([900])
    readings = iter([False, False, True])

    def use() -> int:
        card.loaded = next(readings, True)  # another program asks the model a question between two readings
        return 900 + next(moving)

    moving = iter([0, 200, 400, 600, 800])
    with pytest.raises(ModelUsed):
        MemoryPhase(card, "m", load=card.load, card=use, sleep=lambda _: None).run(8192)


def test_the_record_survives_the_evidence_file_and_the_window_is_the_largest_whole_one() -> None:
    found = ModelMemory(8192, CARD, "PROCESS", 10, 0, 10, 10)
    assert read_record({"at": 1.0, **found.record()}) == found
    seen = [{"models": [{"size": 5, "size_vram": 5, "context_length": 8192}]},
            {"models": [{"size": 7, "size_vram": 5, "context_length": 16384}]}]
    assert base_context(seen) == 8192 and base_context([]) == 8192


@pytest.mark.parametrize("apps", [None, {}, {1: None}])
def test_a_driver_that_names_no_figure_gives_none(apps: dict[int, int | None] | None) -> None:
    assert of_a_process(8192, 9, lambda: apps).refusal == "GPU_MEMORY_NOT_ATTRIBUTABLE"


# -- what decisions make of it -------------------------------------------------------------------------------------------
def _with(mib: int, accelerator: AcceleratorRuntime = AcceleratorRuntime.CUDA, resident: int = 3364,
          memory: ModelMemory | None = None) -> ModelCapabilityProfile:
    base = make_profile()
    return base.model_copy(update={
        "footprint": ResourceFootprint(base_context_tokens=8192, gpu_memory_mib=mib, resident_size_mib=resident),
        "binding": base.binding.model_copy(update={"accelerator": accelerator}),
        "constraints": () if memory is None else constraints_of(memory)})


def _state(profile: ModelCapabilityProfile, gpu: int, ram: int) -> tuple[CandidateState, tuple[str, ...]]:
    need = CapabilityRequirement(floors=(CapabilityFloor(capability=MeasuredCapability.SUMMARIZATION),))
    room = headroom_of(profile, ResourceHeadroom(free_gpu_memory_mib=gpu, available_ram_mib=ram))
    found = assess(profile, need, runtime_state=CandidateState.AVAILABLE, device_state=CandidateState.AVAILABLE, headroom=room)
    return found.state, tuple(item for item in found.reasons if "MEMORY" in item or "RESOURCE" in item)


def test_the_memory_of_others_refused_a_model_that_fits() -> None:
    """6361 MiB was the whole card, 4294 MiB is the model; 5000 MiB were free."""
    assert _state(_with(6361), 5000, 500) == (CandidateState.UNAVAILABLE, ("INSUFFICIENT_MEMORY",))
    assert _state(_with(6361), 5000, 9000)[1] == ("RESOURCE_PRESSURE_PARTIAL_OFFLOAD",)
    assert _state(_with(4294), 5000, 500)[1] == ()


def test_a_model_on_the_processor_needs_main_memory_and_no_card() -> None:
    model = _with(0, AcceleratorRuntime.CPU, 700)
    assert _state(model, 0, 4000)[1] == ()
    assert _state(model, 8000, 500)[1] == ("INSUFFICIENT_MEMORY",)


def test_a_person_can_tell_old_figures_from_own_ones() -> None:
    own = ModelMemory(8192, CARD, "CARD_DIFFERENCE", 4294, 3, REPORTED, REPORTED)
    moved = ModelMemory(8192, CARD, "CARD_DIFFERENCE", 4400, 300, REPORTED, REPORTED)
    host = ModelMemory(8192, PROCESSOR, reported_mib=700)
    assert [memory_basis(_with(1, memory=item)) for item in (None, own, moved, host)] == [WHOLE_CARD, OWN, RANGE, ON_PROCESSOR]
    assert memory_view(_with(6361)) == {"mib": 6361, "basis": WHOLE_CARD, "at_least_mib": None, "measure_again": True}
    assert memory_view(_with(4294, memory=own)) == {"mib": 4294, "basis": OWN, "at_least_mib": REPORTED, "measure_again": False}
