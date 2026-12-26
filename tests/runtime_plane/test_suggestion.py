# SPDX-License-Identifier: AGPL-3.0-only
"""The suggestion: from measurements and free memory only, the same for the same facts, and never a gateway."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pados.compute_node.gateway_contract import load_gateway_contract
from pados.enterprise.classification import DataClassification
from pados.exclusive_inference.evaluate import EVALUATION_SCHEMA
from pados.exclusive_inference.inventory import Resources
from pados.exclusive_inference.live import LARGE, SMALL, evaluation_file
from pados.local_intelligence.live import LiveLocalState
from pados.providers import execution_binding, selection
from pados.runtime_plane.plan import gateway_model_ref
from pados.runtime_plane.suggestion import KINDS, ModelSuggester, _beside, tier_advice
from tests.local_intelligence.live_chain_support import Clock, fake_profiler
from tests.runtime_plane.test_plan import PROFILE, PROJECT, World, world

__all__ = ["world"]
AT = datetime(2026, 12, 24, tzinfo=UTC)


def memory(ram: int, vram: int | None) -> Resources:
    return Resources(ram_total_mib=65_536, ram_available_mib=ram, vram_total_mib=None if vram is None else 24_576,
                     vram_used_mib=None if vram is None else 24_576 - vram, gpu_utilization_percent=None)


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "pados.env"))


def suggest(world: World, *, task: str = "SUMMARY", tokens: int = 100, free: Resources | None = None) -> dict[str, Any]:
    chosen = free or memory(48_000, 20_000)
    return ModelSuggester(world.settings, world.planner, observe=lambda: chosen, clock=lambda: AT).suggest(
        project_id=PROJECT, classification=DataClassification.INTERNAL, task=task, context_tokens=tokens)


def test_nothing_is_suggested_without_an_authorized_model_and_the_refusal_is_shown(world: World) -> None:
    found = suggest(world)
    assert found["suggested"] is None and found["considered"] == [] and found["authority"] == "NONE"
    assert [item["code"] for item in found["refused"]] == ["MODEL_NOT_AUTHORIZED"]


def test_an_authorized_model_is_suggested_with_measured_reasons(world: World) -> None:
    world.authorize(PROFILE.artifact.model_ref)
    first, second = suggest(world), suggest(world)
    assert first == second and first["suggested"]["model_ref"] == PROFILE.artifact.model_ref
    assert "MEASURED_FOR_THIS" in first["suggested"]["reasons"] and 0 < first["suggested"]["success_floor"] <= 1
    assert first["suggested"]["fits_free_memory"] is True


def test_loaded_is_said_about_now_and_not_about_an_older_look(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live: the runtime loaded the model 4 s after the last look, and the suggestion said "loaded": false."""
    world.authorize(PROFILE.artifact.model_ref)
    clock, made = Clock(), []
    clock.now = datetime.now(UTC)

    def shared(chosen: Any) -> LiveLocalState:
        if not made:
            endpoints = selection.live_state(chosen).endpoints
            made.append(LiveLocalState(profiler=fake_profiler(clock), endpoints=endpoints, clock=clock))
            monkeypatch.setitem(selection._LIVE_STATES, next(iter(selection._LIVE_STATES)), made[0])
        return made[0]

    monkeypatch.setattr(execution_binding, "live_state", shared)
    suggest(world)
    assert made[0]._refreshed == clock.now
    clock.now += timedelta(seconds=1)
    suggest(world)
    assert made[0]._refreshed != clock.now  # within the same moment one look is enough
    clock.now += timedelta(seconds=4)
    suggest(world)
    assert made[0]._refreshed == clock.now


def test_the_row_says_what_kind_of_number_the_memory_is(world: World) -> None:
    world.authorize(PROFILE.artifact.model_ref)
    assert suggest(world)["suggested"]["memory_basis"] == "WHOLE_CARD"


def test_a_question_that_does_not_fit_or_a_kind_never_measured_gets_no_suggestion(world: World) -> None:
    world.authorize(PROFILE.artifact.model_ref)
    long = suggest(world, tokens=1_000_000)
    assert long["suggested"] is None and "WINDOW_TOO_SMALL" in long["considered"][0]["reasons"]


def test_no_free_memory_is_said_with_the_planners_reasons(world: World) -> None:
    world.authorize(PROFILE.artifact.model_ref)
    found = suggest(world, free=memory(16, None))
    assert found["considered"][0]["fits_free_memory"] is False and found["considered"][0]["resource_reasons"]


def test_a_gateway_is_never_suggested(world: World) -> None:
    world.authorize(gateway_model_ref("sim-gw", "sim-small", load_gateway_contract(str(world.contract))))
    found = suggest(world)
    assert found["suggested"] is None and "sim-gw" not in json.dumps(found)


def test_the_advice_does_not_say_unmeasured_beside_a_measured_model(world: World) -> None:
    """The row said MEASURED_FOR_THIS and the line below it that nothing is known about small and large models."""
    world.authorize(PROFILE.artifact.model_ref)
    found = suggest(world)
    assert "MEASURED_FOR_THIS" in found["considered"][0]["reasons"]
    assert (found["advice"]["reason"], found["advice"]["tier"]) == ("MEASURED_NOT_COMPARED", "SMALL_MODEL")
    unmeasured = tier_advice(next(iter(KINDS.values())), interactive=False)
    assert unmeasured.reason == "NO_MEASURED_LOCAL_MODEL"
    assert _beside(unmeasured, []) == _beside(unmeasured, [{"success_floor": None}]) == unmeasured  # nothing measured: as it was


def test_the_advice_reads_the_stored_evaluations_and_a_broken_one_is_no_result() -> None:
    def store(tier: str, passed: int) -> None:
        path = evaluation_file(tier)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": EVALUATION_SCHEMA, "categories": {"code": {"passed": passed, "total": 5}}}),
                        encoding="utf-8")

    kind = KINDS["CODE"]
    assert tier_advice(kind, interactive=False).reason == "NO_MEASURED_LOCAL_MODEL"
    store(SMALL, 1)
    store(LARGE, 5)
    assert tier_advice(kind, interactive=False).reason == "LARGE_MODEL_MEASURED_SUFFICIENT"
    evaluation_file(SMALL).write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    assert tier_advice(kind, interactive=False).reason == "EVALUATION_UNREADABLE"
