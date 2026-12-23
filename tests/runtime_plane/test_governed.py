# SPDX-License-Identifier: AGPL-3.0-only
"""Governed calls: another model only when the first can not answer, only an authorized one, the most suitable first."""
from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from pados.compute_node.backends import BackendError, BackendOutput
from pados.compute_node.circuit import reset_circuits
from pados.exclusive_inference.control import Served
from pados.pictures.contract import prepare
from pados.providers import execution_binding, ollama
from pados.providers.execution_binding import BoundExecution, ExecutionBindingRefused, ExecutionIntent, refuse
from pados.providers.ollama import MeasuredChatProvider, MeasuredExecutionFailed, MeasuredExecutionTimeout
from pados.runtime_plane import governed
from pados.runtime_plane.plan import ModelPlanner
from pados.runtime_plane.suitability import Suitability
from pados.runtime_plane.vision import Sight
from tests.pictures.picture_samples import png
from tests.runtime_plane.fake_runtime import FakeRuntime
from tests.runtime_plane.plane_support import plan_for
from tests.runtime_plane.test_plan import PROFILE, PROJECT, World, world

__all__ = ["world"]
SUMMARY = ExecutionIntent.TEXT_SUMMARY


@pytest.fixture(autouse=True)
def _circuits() -> Iterator[None]:
    reset_circuits()
    yield
    reset_circuits()


def bound(name: str, **change: Any) -> BoundExecution:
    with FakeRuntime(model=name) as runtime:
        found = plan_for(runtime).bound
    assert found is not None
    return replace(found, **change)


class Backend:
    def __init__(self, given: BoundExecution, code: str | None) -> None:
        self.given, self.code = given, code

    def run(self, *_: Any, **__: Any) -> BackendOutput:
        if self.code is not None:
            raise BackendError(self.code)
        return BackendOutput("done", {"execution_requested": self.given.execution.model_dump(mode="json"), "eval_count": 3})


def provider(first: BoundExecution, code: str, others: list[BoundExecution], monkeypatch: pytest.MonkeyPatch,
             second: str | None = None) -> MeasuredChatProvider:
    monkeypatch.setattr(ollama, "_backend", lambda item: Backend(item, code if item.model_ref == first.model_ref else second))
    return MeasuredChatProvider(first, alternatives=lambda _: others)


@pytest.mark.parametrize("code", ["ENDPOINT_FAILURE:ConnectError", "BACKEND_HTTP_503", "MODEL_NOT_FOUND"])
def test_another_model_answers_and_the_evidence_names_the_one_that_failed(code: str,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = bound("first:1b"), bound("second:1b")
    call = provider(first, code, [second], monkeypatch)
    assert asyncio.run(call.chat("x")) == "done"
    assert call.last_evidence is not None and call.last_evidence["model_ref"] == second.model_ref
    assert call.last_evidence["fallback_from"] == {"model": "first:1b", "model_ref": first.model_ref, "code": code}
    assert call.bound.timeout_seconds <= first.timeout_seconds


@pytest.mark.parametrize("code", ["OUTPUT_TRUNCATED", "EMPTY_COMPLETION", "MODEL_ARTIFACT_MISMATCH", "MODEL_QUEUE_FULL",
                                  "EXECUTION_CONFIG_NOT_APPLIED:reasoning_mode"])
def test_an_answer_or_a_refusal_never_leads_to_another_model(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    call = provider(bound("first:1b"), code, [bound("second:1b")], monkeypatch)
    with pytest.raises(MeasuredExecutionFailed, match=code.split(":")[0]):
        asyncio.run(call.chat("x"))
    assert call.last_evidence is not None and "fallback_from" not in call.last_evidence


def test_a_timeout_and_a_second_failure_end_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second, third = bound("first:1b"), bound("second:1b"), bound("third:1b")
    with pytest.raises(MeasuredExecutionTimeout):
        asyncio.run(provider(first, "BACKEND_TIMEOUT", [second], monkeypatch).chat("x"))
    call = provider(first, "BACKEND_HTTP_500", [second, third], monkeypatch, second="BACKEND_HTTP_502")
    with pytest.raises(MeasuredExecutionFailed, match="BACKEND_HTTP_502"):
        asyncio.run(call.chat("x"))
    assert call.bound.model_ref == second.model_ref


def test_the_others_are_authorized_for_the_project_and_the_intent(world: World) -> None:
    assert world.planner.local_bindings(SUMMARY, project_id=PROJECT) == []
    world.authorize(PROFILE.artifact.model_ref)
    (found,) = world.planner.local_bindings(SUMMARY, project_id=PROJECT)
    assert found.intent is SUMMARY and found.model_ref == PROFILE.artifact.model_ref
    assert world.planner.local_bindings(SUMMARY, project_id="another-project") == []


def _refusing(code: str) -> Any:
    def resolve(*_: Any, **__: Any) -> BoundExecution:
        raise refuse(code)
    return resolve


def test_only_an_absent_model_leads_to_another_one_at_binding(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    other = bound("second:1b")
    monkeypatch.setattr(ModelPlanner, "local_bindings", lambda *_, **__: [other])
    monkeypatch.setattr(execution_binding, "resolve_bound_execution", _refusing("LIVE_BINDING_REFUSED"))
    found = governed.choose(world.settings, SUMMARY, PROJECT)
    assert found.bound is other and found.fallback_from is not None and found.fallback_from["code"] == "LIVE_BINDING_REFUSED"
    for code in ("MODEL_NOT_AUTHORIZED", "PROVIDER_DISABLED", "MEASURED_INELIGIBLE", "PROVIDER_CLASSIFICATION_NOT_ADMITTED"):
        monkeypatch.setattr(execution_binding, "resolve_bound_execution", _refusing(code))
        with pytest.raises(ExecutionBindingRefused, match=code):
            governed.choose(world.settings, SUMMARY, PROJECT)


def test_a_running_session_answers_only_when_its_model_is_authorized(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    usual, own = bound("first:1b"), bound("large.gguf")
    assert own.selection is not None
    own = replace(own, selection=replace(own.selection, provider_id="exclusive-session"))
    monkeypatch.setattr(execution_binding, "resolve_bound_execution", lambda *_, **__: usual)
    monkeypatch.setattr(governed, "running_model", lambda: Served("http://127.0.0.1:1", "large.gguf", "x", 8192))
    monkeypatch.setattr(ModelPlanner, "local_bindings", lambda *_, **__: [usual])
    assert governed.choose(world.settings, SUMMARY, PROJECT).bound is usual  # refused later by the book
    monkeypatch.setattr(ModelPlanner, "local_bindings", lambda *_, **__: [usual, own])
    chosen = governed.choose(world.settings, SUMMARY, PROJECT)
    assert chosen.bound is own and chosen.chosen_by == "EXCLUSIVE_SESSION_RUNNING"


def test_the_order_is_fixed_and_measured() -> None:
    def item(name: str, fits: bool, floor: float | None, resident: bool = False, first: float | None = 1.0) -> Suitability:
        return Suitability(fits, floor, resident, first, ("p", name))

    items = [item("too-large", False, 0.9), item("good", True, 0.8), item("weak", True, 0.3),
             item("good-loaded", False, 0.8, resident=True), item("unmeasured", True, None), item("good-b", True, 0.8, first=0.5)]
    assert [entry.name[1] for entry in sorted(items, key=lambda entry: entry.order)] == [
        "good-loaded", "good-b", "good", "weak", "unmeasured", "too-large"]


# --- a step with pictures ---------------------------------------------------------------------------------------------
def test_pictures_go_only_to_a_model_known_to_see(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    blind, sees, also = bound("blind:1b"), bound("sees:1b"), bound("also:1b")
    monkeypatch.setattr(ModelPlanner, "local_bindings", lambda *_, **__: [blind, sees, also])
    monkeypatch.setattr(governed.VisionBook, "of", lambda _self, _item, model, _ref: Sight(
        {"blind:1b": False}.get(model, True), "RUNTIME"))
    found = governed.choose_seeing(world.settings, PROJECT)
    assert found.bound is sees and found.chosen_by == "MODEL_SEES_PICTURES" and governed.model_that_sees(world.settings, PROJECT)
    assert found.alternatives is not None and list(found.alternatives(sees)) == [also]
    monkeypatch.setattr(ModelPlanner, "local_bindings", lambda *_, **__: [blind])
    assert governed.model_that_sees(world.settings, PROJECT) is False
    with pytest.raises(ExecutionBindingRefused, match="NO_LOCAL_MODEL_SEES_PICTURES"):
        governed.choose_seeing(world.settings, PROJECT)


def test_a_running_session_sees_first(monkeypatch: pytest.MonkeyPatch, world: World) -> None:
    usual, own, sight = bound(world.settings.chat_model), bound("large.gguf"), {"large.gguf": True}
    assert own.selection is not None
    own = replace(own, selection=replace(own.selection, provider_id="exclusive-session"))
    real = ModelPlanner.providers
    session = world.planner.providers()[0].model_copy(update={"provider_id": "exclusive-session"})
    monkeypatch.setattr(ModelPlanner, "providers", lambda self: [*real(self), session])
    monkeypatch.setattr(ModelPlanner, "local_bindings", lambda *_, **__: [usual, own])
    monkeypatch.setattr(governed.VisionBook, "of", lambda _self, _item, model, _ref: Sight(sight.get(model, True), "RUNTIME"))
    assert governed.choose_seeing(world.settings, PROJECT).bound is usual  # no session runs
    monkeypatch.setattr(governed, "running_model", lambda: Served("http://127.0.0.1:1", "large.gguf", "x", 8192))
    chosen = governed.choose_seeing(world.settings, PROJECT)
    assert (chosen.bound, chosen.chosen_by, chosen.alternatives) == (own, "EXCLUSIVE_SESSION_RUNNING", None)
    sight["large.gguf"] = False
    assert governed.choose_seeing(world.settings, PROJECT).bound is usual  # refused later by the book


def test_the_call_carries_the_pictures_and_the_evidence_their_digests(monkeypatch: pytest.MonkeyPatch) -> None:
    first, picture, asked = bound("sees:1b"), prepare(png()), []

    class Seeing(Backend):
        def run(self, _capability: Any, _model: Any, item: Any, **more: Any) -> BackendOutput:
            asked.append(item)
            return super().run(**more)

    monkeypatch.setattr(ollama, "_backend", lambda item: Seeing(item, None))
    call = MeasuredChatProvider(first, pictures=(picture,))
    asyncio.run(call.chat("What is it?"))
    assert asked[0]["pictures"] == (picture,) and call.last_evidence is not None
    assert call.last_evidence["pictures"] == [picture.sha256]
