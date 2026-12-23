# SPDX-License-Identifier: AGPL-3.0-only
"""Streamed chat on the runtimes PADOS drives directly: Ollama, llama.cpp and OpenAI-compatible servers.

The request bodies are those of the non-streaming adapters (``ollama_chat_body``, ``llama_cpp_chat_body``); only the
transport differs. What the adapters check after a call is checked here too: reasoning that ran although the measured
configuration disables it, the served model and window of a llama.cpp server before and after the call.

A generic OpenAI-compatible server cannot confirm its context window. It is accepted only with the owner's statement of
it, which must equal the measured window; the result says ``OWNER_DECLARED``.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from pados.compute_node.backends import (
    _THINK_BLOCK,
    LLAMA_CPP_NATIVE,
    BackendError,
    LlamaCppServerBackend,
    Messages,
    llama_cpp_chat_body,
    ollama_chat_body,
    pictures_of,
)
from pados.compute_node.line_stream import CancelToken, post_lines
from pados.enterprise.secrets import SecretValue
from pados.pictures.contract import Picture
from pados.resources.capability_profile import ExecutionConfig, ReasoningMode

STREAMING_FAMILIES = frozenset({"ollama", LLAMA_CPP_NATIVE, "llama_cpp", "openai_compatible", "mlx_openai_compatible"})
OnText = Callable[[str], None]


@dataclass(frozen=True)
class StreamRequest:
    family: str
    endpoint: str
    model: str
    messages: Messages
    execution: ExecutionConfig
    timeout_seconds: float
    credential: SecretValue | None = None
    artifact_root: str | None = None
    projector: str | None = None  # the file for pictures that belongs to the pinned digest
    pinned_digest: str | None = None
    declared_context: int | None = None
    tools: tuple[dict[str, Any], ...] = ()
    schema: dict[str, Any] | None = None
    pictures: tuple[Picture, ...] = ()


@dataclass(frozen=True)
class StreamResult:
    """``finish`` is ``stop`` or ``length`` as the runtime reported it. Counts are None when it reported none."""

    content: str
    finish: str | None
    input_tokens: int | None
    output_tokens: int | None
    context_basis: str
    thinking_chars: int = 0
    tool_calls: tuple[dict[str, Any], ...] = ()
    counters: Mapping[str, int] = field(default_factory=dict)


@dataclass
class _Fold:
    """Collects one answer from its pieces. Reasoning is counted, never kept or shown."""

    on_text: OnText
    parts: list[str] = field(default_factory=list)
    thinking: int = 0
    finish: str | None = None
    counters: dict[str, int] = field(default_factory=dict)
    tools: dict[int, dict[str, str]] = field(default_factory=dict)

    def text(self, value: object) -> None:
        if isinstance(value, str) and value:
            self.parts.append(value)
            self.on_text(value)

    def count(self, source: Mapping[str, Any], names: Mapping[str, str]) -> None:
        for theirs, ours in names.items():
            value = source.get(theirs)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                self.counters[ours] = value

    def result(self, basis: str) -> StreamResult:
        calls = tuple({"function": {"name": item["name"], "arguments": _arguments(item["arguments"])}}
                      for _, item in sorted(self.tools.items()))
        return StreamResult("".join(self.parts), self.finish, self.counters.get("input"), self.counters.get("output"),
                            basis, self.thinking, calls, dict(self.counters))


def _arguments(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _document(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except ValueError:
        raise BackendError("BACKEND_SCHEMA_INVALID") from None
    if not isinstance(value, dict):
        raise BackendError("BACKEND_SCHEMA_INVALID")
    if value.get("error"):
        raise BackendError("BACKEND_REPORTED_ERROR")  # its text can hold paths or prompts
    return value


_OLLAMA_COUNTS = {"prompt_eval_count": "input", "eval_count": "output", "prompt_eval_duration": "input_ns",
                  "eval_duration": "output_ns", "load_duration": "load_ns", "total_duration": "total_ns"}


def _fold_ollama(lines: Iterator[bytes], fold: _Fold) -> bool:
    for line in lines:
        if not line.strip():
            continue
        document = _document(line)
        message = document.get("message") or {}
        fold.text(message.get("content"))
        fold.thinking += len(message.get("thinking") or "")
        for index, call in enumerate(message.get("tool_calls") or [], start=len(fold.tools)):
            function = call.get("function") or {}
            fold.tools[index] = {"name": str(function.get("name")), "arguments": json.dumps(function.get("arguments"))}
        if document.get("done"):
            fold.finish = document.get("done_reason")
            fold.count(document, _OLLAMA_COUNTS)
            return True
    return False


def _fold_openai(lines: Iterator[bytes], fold: _Fold) -> bool:
    for line in lines:
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            return True
        document = _document(payload)
        fold.count(document.get("usage") or {}, {"prompt_tokens": "input", "completion_tokens": "output"})
        timings = document.get("timings") or {}
        for theirs, ours in (("prompt_ms", "input_ns"), ("predicted_ms", "output_ns")):
            if isinstance(timings.get(theirs), int | float):
                fold.counters[ours] = int(timings[theirs] * 1_000_000)
        for choice in document.get("choices") or []:
            delta = choice.get("delta") or {}
            fold.text(delta.get("content"))
            fold.thinking += len(delta.get("reasoning_content") or "")
            for call in delta.get("tool_calls") or []:
                known = fold.tools.setdefault(int(call.get("index") or 0), {"name": "", "arguments": ""})
                function = call.get("function") or {}
                known["name"] += function.get("name") or ""
                known["arguments"] += function.get("arguments") or ""
            fold.finish = choice.get("finish_reason") or fold.finish
    return fold.finish is not None


def _openai_body(request: StreamRequest) -> dict[str, Any]:
    """A generic server gets only standard fields; the reasoning switch is specific to llama.cpp."""
    body = llama_cpp_chat_body(request.model, request.messages, max_output_tokens=request.execution.max_output_tokens,
                               execution=request.execution, schema=request.schema, pictures=request.pictures)
    if request.family != LLAMA_CPP_NATIVE:
        body = {key: value for key, value in body.items() if key != "chat_template_kwargs"}
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    return {**body, "tools": list(request.tools)} if request.tools else body


def _native_check(request: StreamRequest) -> Callable[[], object]:
    backend = LlamaCppServerBackend("pados-stream", request.endpoint, artifact_root=request.artifact_root,
                                    projector=request.projector, pinned_digests={request.model: request.pinned_digest})
    return lambda: backend.verify_served(request.model, request.execution)


def _context_basis(request: StreamRequest) -> str:
    if request.family in {"ollama", LLAMA_CPP_NATIVE}:
        return "APPLIED" if request.family == "ollama" else "VERIFIED"
    if request.declared_context != request.execution.context_window:
        raise BackendError("EXECUTION_CONFIG_MISMATCH:context_window")
    return "OWNER_DECLARED"


def stream_chat(request: StreamRequest, *, cancel: CancelToken, on_text: OnText,
                on_sent: Callable[[], None] = lambda: None) -> StreamResult:
    """Run one chat call and report each piece of text as it arrives. Raises ``BackendError``.

    ``on_sent`` runs when the chat request leaves for the runtime; the checks before it do not count."""
    if request.family not in STREAMING_FAMILIES:
        raise BackendError("STREAMING_UNSUPPORTED")
    basis = _context_basis(request)
    pictures_of({"pictures": request.pictures})  # raises for one that was not prepared
    check = _native_check(request) if request.family == LLAMA_CPP_NATIVE else None
    served = check() if check is not None else None
    fold = _Fold(on_text)
    if request.family == "ollama":
        body = {**ollama_chat_body(request.model, request.messages, max_output_tokens=request.execution.max_output_tokens,
                                   execution=request.execution, schema=request.schema, pictures=request.pictures), "stream": True}
        body = {**body, "tools": list(request.tools)} if request.tools else body
        path, reader = "/api/chat", _fold_ollama
    else:
        body, path, reader = _openai_body(request), "/v1/chat/completions", _fold_openai
    complete = reader(post_lines(request.endpoint, path, body, timeout_seconds=request.timeout_seconds, cancel=cancel,
                                 credential=request.credential, on_sent=on_sent), fold)
    if not complete:
        raise BackendError("BACKEND_STREAM_ENDED_EARLY")
    inline = "".join(_THINK_BLOCK.findall("".join(fold.parts))).strip()
    if request.execution.reasoning_mode is ReasoningMode.DISABLED and (fold.thinking or inline):
        raise BackendError("EXECUTION_CONFIG_NOT_APPLIED:reasoning_mode")
    if check is not None and check() != served:
        raise BackendError("RUNTIME_CHANGED_DURING_EXECUTION")
    if not "".join(fold.parts).strip() and not fold.tools:
        raise BackendError("EMPTY_COMPLETION")
    return fold.result(basis)
