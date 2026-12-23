# SPDX-License-Identifier: AGPL-3.0-only
"""Streaming adapters against a real loopback server: order, truth of the counts, and stopping."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pados.compute_node.artifact_identity import LocalArtifactIdentity
from pados.compute_node.backends import BackendError
from pados.compute_node.line_stream import CancelToken, post_lines
from pados.compute_node.streaming import StreamRequest, stream_chat
from pados.enterprise.secrets import SecretValue
from pados.resources.capability_profile import ExecutionConfig, ReasoningMode
from tests.runtime_plane.fake_runtime import FakeRuntime

CONFIG = ExecutionConfig(context_window=8192, reasoning_mode=ReasoningMode.DISABLED, temperature=0.0, seed=42,
                         max_output_tokens=768)


def request_for(runtime: FakeRuntime, family: str = "ollama", **change: Any) -> StreamRequest:
    values: dict[str, Any] = {"family": family, "endpoint": runtime.url, "model": runtime.model, "execution": CONFIG,
                              "messages": [{"role": "user", "content": "hi"}], "timeout_seconds": 20.0, **change}
    return StreamRequest(**values)


@pytest.mark.parametrize("family", ["ollama", "openai_compatible"])
def test_pieces_arrive_in_order_with_the_runtimes_own_counts(family: str) -> None:
    seen: list[str] = []
    with FakeRuntime() as runtime:
        result = stream_chat(request_for(runtime, family, declared_context=8192), cancel=CancelToken(), on_text=seen.append)
        body = runtime.requests[0]["body"]
    assert seen == ["Hello", " world"] and result.content == "Hello world"
    assert (result.input_tokens, result.output_tokens, result.finish) == (7, 2, "stop")
    assert body["stream"] is True
    if family == "ollama":
        assert body["options"]["num_ctx"] == 8192 and body["think"] is False and result.context_basis == "APPLIED"
    else:
        assert "chat_template_kwargs" not in body and result.context_basis == "OWNER_DECLARED"


def test_missing_counts_stay_missing() -> None:
    with FakeRuntime(usage=False) as runtime:
        result = stream_chat(request_for(runtime), cancel=CancelToken(), on_text=lambda _: None)
    assert result.input_tokens is None and result.output_tokens is None


@pytest.mark.parametrize("silent", [0.0, 30.0])
def test_cancel_closes_the_connection_even_before_the_first_byte(silent: float) -> None:
    cancel = CancelToken()
    with FakeRuntime(pieces=("x",) * 400, delay=0.05, silent_seconds=silent) as runtime:
        threading.Timer(0.6, cancel.cancel).start()
        started = time.monotonic()
        with pytest.raises(BackendError, match="^CANCELLED$"):
            stream_chat(request_for(runtime), cancel=cancel, on_text=lambda _: None)
        assert time.monotonic() - started < 5
        if not silent:
            assert runtime.client_left.wait(5)


def test_the_whole_call_has_one_deadline() -> None:
    with FakeRuntime(pieces=("x",) * 400, delay=0.05) as runtime, pytest.raises(BackendError, match="^BACKEND_TIMEOUT$"):
        stream_chat(request_for(runtime, timeout_seconds=0.7), cancel=CancelToken(), on_text=lambda _: None)


@pytest.mark.parametrize(("change", "code"), [
    ({"status": 404}, "MODEL_NOT_FOUND"), ({"status": 500}, "BACKEND_HTTP_500"),
    ({"cut": True}, "BACKEND_STREAM_ENDED_EARLY"), ({"pieces": ()}, "EMPTY_COMPLETION"),
    ({"thinking": "hm"}, "EXECUTION_CONFIG_NOT_APPLIED:reasoning_mode"),
    ({"pieces": ("<think>hm</think>", "ok")}, "EXECUTION_CONFIG_NOT_APPLIED:reasoning_mode")])
def test_failures_are_closed_codes(change: dict[str, Any], code: str) -> None:
    with FakeRuntime(**change) as runtime, pytest.raises(BackendError) as caught:
        stream_chat(request_for(runtime), cancel=CancelToken(), on_text=lambda _: None)
    assert caught.value.code == code


def test_nothing_listens() -> None:
    with FakeRuntime() as runtime:
        request = request_for(runtime)
    with pytest.raises(BackendError, match="^ENDPOINT_FAILURE:"):
        stream_chat(request, cancel=CancelToken(), on_text=lambda _: None)


@pytest.mark.parametrize("declared", [None, 4096])
def test_a_generic_server_needs_the_owners_matching_context_statement(declared: int | None) -> None:
    with FakeRuntime() as runtime, pytest.raises(BackendError, match="^EXECUTION_CONFIG_MISMATCH:context_window$"):
        stream_chat(request_for(runtime, "openai_compatible", declared_context=declared), cancel=CancelToken(),
                    on_text=lambda _: None)
    assert runtime.requests == []


def test_llama_cpp_is_checked_against_the_pinned_file(tmp_path: Path) -> None:
    model = tmp_path / "m.gguf"
    model.write_bytes(b"GGUF weights")
    artifact = LocalArtifactIdentity(tmp_path).identify(str(model))
    assert artifact is not None
    with FakeRuntime(model="m", model_path=str(model)) as runtime:
        good = request_for(runtime, "llama_cpp_native", artifact_root=str(tmp_path), pinned_digest=artifact.manifest_digest)
        assert stream_chat(good, cancel=CancelToken(), on_text=lambda _: None).context_basis == "VERIFIED"
        assert runtime.requests[0]["body"]["chat_template_kwargs"] == {"enable_thinking": False}
        model.write_bytes(b"GGUF others!")
        with pytest.raises(BackendError, match="^MODEL_ARTIFACT_MISMATCH$"):
            stream_chat(good, cancel=CancelToken(), on_text=lambda _: None)


def test_public_addresses_are_refused_and_the_key_is_only_a_header() -> None:
    with pytest.raises(BackendError, match="^ENDPOINT_NOT_PRIVATE$"):
        list(post_lines("https://8.8.8.8", "/v1", {}, timeout_seconds=1, cancel=CancelToken()))
    with FakeRuntime() as runtime:
        stream_chat(request_for(runtime, credential=SecretValue("k-1")), cancel=CancelToken(), on_text=lambda _: None)
    sent = runtime.requests[0]
    assert sent["headers"]["authorization"] == "Bearer k-1" and "k-1" not in str(sent["body"])
