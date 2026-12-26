# SPDX-License-Identifier: AGPL-3.0-only
"""Pictures through the real adapters against the loopback stand-in (SIMULATED: no model looks at anything here)."""
from __future__ import annotations

import base64
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from pados.compute_node.backends import BACKEND_KINDS, BackendError, DeterministicBackend, OpenAICompatibleBackend
from pados.compute_node.circuit import reset_circuits
from pados.compute_node.gateway import GatewayBackend
from pados.compute_node.gateway_contract import parse_gateway_contract
from pados.compute_node.line_stream import CancelToken
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.streaming import stream_chat
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.pictures import probe
from pados.pictures.contract import Picture, prepare
from pados.pictures.cost import MOST_PER_PICTURE, estimate_pictures, estimate_size
from pados.pictures.wire import ollama_messages, openai_messages
from pados.runtime_plane.calls import CallFailed
from pados.runtime_plane.spending_guard import most_input_tokens
from pados.runtime_plane.vision import VisionBook, forget_reported
from tests.compute_node.gateway_support import sim_contract
from tests.pictures.picture_samples import PLACE, png
from tests.runtime_plane.fake_runtime import FakeRuntime
from tests.runtime_plane.plane_support import book_in, plan_for
from tests.runtime_plane.test_streaming import request_for

PICTURE = prepare(png())


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    reset_circuits()
    forget_reported()
    yield


def vision(folder: Path) -> VisionBook:
    return VisionBook(Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(folder / "providers.json")))


# --- how a picture travels --------------------------------------------------------------------------------------------
def test_ollama_and_openai_get_the_picture_with_the_last_question() -> None:
    with FakeRuntime() as runtime:
        stream_chat(request_for(runtime, pictures=(PICTURE,)), cancel=CancelToken(), on_text=lambda _: None)
        stream_chat(request_for(runtime, "openai_compatible", declared_context=8192, pictures=(PICTURE,)),
                    cancel=CancelToken(), on_text=lambda _: None)
        ollama, openai = (item["body"]["messages"][-1] for item in runtime.requests)
    assert base64.b64decode(ollama["images"][0]) == PICTURE.data and ollama["content"] == "hi"
    assert openai["content"] == [{"type": "text", "text": "hi"},
                                 {"type": "image_url", "image_url": {"url": PICTURE.data_uri}}]


def test_only_the_last_question_changes() -> None:
    messages = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}]
    for form in (ollama_messages, openai_messages):
        assert form(messages, [PICTURE])[:2] == messages[:2] and form(messages, []) == messages
    assert messages[2] == {"role": "user", "content": "c"}


@pytest.mark.parametrize("bad", [
    [Picture("image/png", 8, 6, png(8, 6, (b"tEXt", PLACE)))], [PICTURE] * 5, ["x"], "x", [Picture("image/png", 1, 1, PICTURE.data)]])
def test_no_adapter_sends_a_picture_that_was_not_prepared(bad: Any) -> None:
    item = {"messages": [{"role": "user", "content": "hi"}], "pictures": bad}
    with FakeRuntime() as runtime:
        for kind in ("ollama", "openai_compatible", "llama_cpp_native"):
            with pytest.raises(BackendError, match="^PICTURE_"):
                BACKEND_KINDS[kind]("b", endpoint=runtime.url).run(NodeCapability.LOCAL_INFERENCE, "tiny:1b", item,
                                                                   max_output_tokens=8, timeout_seconds=5)
        with pytest.raises(BackendError, match="^PICTURE_"):
            stream_chat(request_for(runtime, pictures=tuple(bad)), cancel=CancelToken(), on_text=lambda _: None)
        assert runtime.requests == []


def test_a_backend_without_a_model_does_not_pretend_to_see() -> None:
    with pytest.raises(BackendError, match="MODEL_CANNOT_SEE_PICTURES"):
        DeterministicBackend().run(NodeCapability.LOCAL_INFERENCE, DeterministicBackend.MODEL,
                                   {"text": "hi", "pictures": [PICTURE]}, max_output_tokens=8, timeout_seconds=5)


def test_a_gateway_contract_without_messages_refuses_instead_of_dropping_the_picture() -> None:
    document = sim_contract("http://127.0.0.1:9")
    document["chat"]["request_template"] = {"m": "{{model}}", "p": "{{prompt}}", "n": "{{max_output_tokens}}"}
    gateway = GatewayBackend("gw", contract=parse_gateway_contract(document))
    with pytest.raises(BackendError, match="GATEWAY_CONTRACT_HAS_NO_PLACE_FOR_PICTURES"):
        gateway.run(NodeCapability.LOCAL_INFERENCE, "m", {"text": "hi", "pictures": [PICTURE]}, max_output_tokens=8,
                    timeout_seconds=1, classification=DataClassification.PUBLIC)


# --- what it costs ----------------------------------------------------------------------------------------------------
def test_a_picture_counts_in_the_window_and_in_the_spending_ceiling() -> None:
    assert estimate_pictures([PICTURE]) == 768 and estimate_size(2800, 1400) == 5000
    message = [{"role": "user", "content": "hi"}]
    assert most_input_tokens(message, [PICTURE, PICTURE]) == most_input_tokens(message) + 2 * MOST_PER_PICTURE
    assert Decimal(most_input_tokens(message, [PICTURE])) > estimate_pictures([PICTURE])


# --- who can see ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("abilities", "expected"), [(["completion", "vision"], True), (["completion"], False), (None, None)])
def test_ollama_says_whether_a_model_sees(tmp_path: Path, abilities: list[str] | None, expected: bool | None) -> None:
    with FakeRuntime(abilities=abilities) as runtime:
        sight = vision(tmp_path).of_plan(plan_for(runtime))
    assert sight.supported is expected and sight.basis == ("UNKNOWN" if expected is None else "RUNTIME")
    assert sight.refusal == {True: None, False: "MODEL_CANNOT_SEE_PICTURES", None: "MODEL_SIGHT_UNKNOWN"}[expected]


@pytest.mark.parametrize("projector", [True, False])
def test_llama_cpp_says_whether_a_projector_is_loaded(tmp_path: Path, projector: bool) -> None:
    with FakeRuntime(modalities={"vision": projector}) as runtime:
        plan = plan_for(runtime, kind="llama_cpp_native")
        named = replace(plan, provider=plan.provider.model_copy(update={"projector": str(tmp_path / "mmproj.gguf")}))
        assert vision(tmp_path).of_plan(named).supported is projector
        unnamed = vision(tmp_path).of_plan(plan)  # it can not be told which file the server loaded
        assert (unnamed.supported, unnamed.refusal) == ((None, "PROJECTOR_NOT_NAMED") if projector
                                                        else (False, "MODEL_CANNOT_SEE_PICTURES"))


def test_a_name_proves_nothing(tmp_path: Path) -> None:
    with FakeRuntime(model="super-vision:1b") as runtime:
        assert vision(tmp_path).of_plan(plan_for(runtime, kind="openai_compatible")).supported is None


def test_a_check_is_passed_only_by_the_digits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe, "new_digits", lambda: "4071")
    book = vision(tmp_path)
    with FakeRuntime(pieces=("I cannot see pictures",)) as runtime:
        plan = plan_for(runtime, kind="openai_compatible")
        assert book.check(plan, book=book_in(tmp_path), spending=None).supported is False
        runtime.pieces = ("The digits are 4 0 7 1.",)
        assert book.check(plan, book=book_in(tmp_path), spending=None).supported is True
        found = vision(tmp_path).of_plan(plan)
        assert (found.supported, found.basis) == (True, "CHECK")
        parts = runtime.requests[-1]["body"]["messages"][-1]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "4071" not in book.path.read_text() and "digits are" not in book.path.read_text()
    with FakeRuntime() as other:  # the same model name at another address was not checked
        assert vision(tmp_path).of_plan(plan_for(other, kind="openai_compatible")).supported is None


def test_a_server_that_refuses_pictures_failed_and_one_that_is_down_is_unknown(tmp_path: Path) -> None:
    book = vision(tmp_path)
    with FakeRuntime(status=400) as runtime:
        plan = plan_for(runtime, kind="openai_compatible")
        assert book.check(plan, book=book_in(tmp_path), spending=None).supported is False
    book.path.unlink()
    with pytest.raises(CallFailed):
        book.check(plan, book=book_in(tmp_path), spending=None)
    assert not book.path.exists() and book.of_plan(plan).supported is None


@pytest.mark.parametrize("status", [401, 403, 408, 409, 429, 500, 503])
def test_only_an_answer_about_the_picture_is_kept(tmp_path: Path, status: int) -> None:
    book = vision(tmp_path)
    with FakeRuntime(status=status) as runtime:
        plan = plan_for(runtime, kind="openai_compatible")
        with pytest.raises(CallFailed, match=f"BACKEND_HTTP_{status}"):
            book.check(plan, book=book_in(tmp_path), spending=None)
        runtime.status = 404
        with pytest.raises(CallFailed, match="MODEL_NOT_FOUND"):
            book.check(plan, book=book_in(tmp_path), spending=None)
    assert not book.path.exists() and book.of_plan(plan).refusal == "MODEL_SIGHT_UNKNOWN"


def test_every_check_that_was_sent_is_reported_as_used(tmp_path: Path) -> None:
    book, used = vision(tmp_path), []  # type: ignore[var-annotated]
    with FakeRuntime() as runtime:
        plan = plan_for(runtime, kind="openai_compatible")
        book.check(plan, book=book_in(tmp_path), spending=None, project_id="p", used=used.append)
        runtime.status = 429
        with pytest.raises(CallFailed):
            book.check(plan, book=book_in(tmp_path), spending=None, project_id="p", used=used.append)
    first, second = used
    assert (first.purpose, first.outcome, first.project_id) == ("PICTURE_CHECK", "SUCCEEDED", "p")
    assert (first.tokens_in.value, first.tokens_in.basis) == (7, "MEASURED")
    assert (second.outcome, second.error_code, second.tokens_in.value) == ("FAILED", "BACKEND_HTTP_429", None)


def test_the_check_picture_is_a_real_picture() -> None:
    found = probe.draw("0189")
    assert (found.width, found.height) == (32 * 14, 13 * 14) and prepare(found.data) == found
    assert probe.passed("0189", "0189") and not probe.passed("01890", "0189") and not probe.passed("", "0189")
    assert len({probe.new_digits() for _ in range(20)}) > 10


def test_the_zero_has_nothing_inside() -> None:
    """A stroke through the zero was read as a nine: qwen3-vl:2b, which sees well, failed 20 of 100 checks."""
    rows = probe._FONT["0"].split()
    assert all(row[1:4] == "000" for row in rows[1:-1])


def test_a_model_without_sight_has_one_chance_in_ten_thousand() -> None:
    """Every digit can come at every place, each has its own form, and only all of them in order pass."""
    assert probe.LENGTH == 4 and len(set(probe._FONT.values())) == 10 == len(probe._FONT)
    drawn = "".join(probe.new_digits() for _ in range(400))
    assert len(drawn) == 1600 and set(drawn) == set("0123456789")
    digits = "4071"
    assert sum(probe.passed(f"{guess:04}", digits) for guess in range(10_000)) == 1
    for answer in ("I can not see a picture.", "4 3 2 1", "4070 4071", "471", "0123456789"):
        assert not probe.passed(answer, digits)


def test_openai_answers_without_streaming_get_it_too() -> None:
    seen: list[Any] = []

    def transport(_method: str, _url: str, body: Any, _timeout: float) -> tuple[int, Any]:
        seen.append(body)
        return 200, {"choices": [{"message": {"content": "ok"}}]}

    OpenAICompatibleBackend("b", "http://127.0.0.1:9", transport=transport).run(
        NodeCapability.LOCAL_INFERENCE, "m", {"text": "hi", "pictures": [PICTURE]}, max_output_tokens=8, timeout_seconds=5)
    assert seen[0]["messages"][0]["content"][1]["type"] == "image_url"
