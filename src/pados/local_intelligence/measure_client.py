# SPDX-License-Identifier: AGPL-3.0-only
"""The benchmark's client for a server that holds one model with a fixed window (llama.cpp, OpenAI-compatible).

It drives the same streaming adapter that later serves governed calls, so what is measured is what will run. The
benchmark's context is a fixed 8192 tokens; a server started with another window is refused, never measured as if it
had that one.
"""
from __future__ import annotations

import time
from typing import Any

import httpx

from pados.compute_node.backends import LLAMA_CPP_NATIVE, BackendError
from pados.compute_node.line_stream import BACKEND_TIMEOUT, CancelToken
from pados.compute_node.streaming import StreamRequest, StreamResult, stream_chat
from pados.enterprise.secrets import SecretValue
from pados.local_intelligence.benchmark import SEED, OllamaClient, TotalDeadlineExceeded
from pados.local_intelligence.runtimes import RuntimeEndpoint
from pados.resources.capability_profile import ExecutionConfig, OutputConstraint, ReasoningMode

BENCHMARK_CONTEXT = 8192


class RuntimeCallError(httpx.HTTPError):
    """A closed adapter code, in the error family the benchmark records as a failed call."""


class FixedWindowClient(OllamaClient):
    can_unload = False
    max_context = BENCHMARK_CONTEXT

    def __init__(self, target: RuntimeEndpoint, *, digest: str, version: str, credential: SecretValue | None = None,
                 timeout: float = 600.0) -> None:
        super().__init__(target.endpoint, timeout=timeout)
        self.target, self.digest, self.version = target, digest, version
        self.reasoning_switch = target.runtime_type == LLAMA_CPP_NATIVE
        self._credential = credential
        self._model = ""

    def get(self, path: str) -> dict[str, Any]:
        """The two reports the benchmark asks for, from what this server can say."""
        with self._client(10.0) as client:
            headers = {"authorization": f"Bearer {self._credential.reveal()}"} if self._credential else {}
            client.get("/v1/models", headers=headers).raise_for_status()
        if path == "/api/version":
            return {"version": self.version}
        return {"models": [{"name": self._model, "digest": self.digest, "context_length": BENCHMARK_CONTEXT}]}

    def unload(self, model: str) -> None:
        raise RuntimeCallError("RUNTIME_CANNOT_UNLOAD")

    def chat(self, model: str, task_messages: tuple[dict[str, str], ...], *, num_ctx: int, num_predict: int,
             think: bool, format: dict[str, Any] | None = None, tools: tuple[dict[str, Any], ...] = (),
             timeout: float | None = None, keep_alive: str = "", deadline_s: float | None = None) -> dict[str, Any]:
        self._model = model
        execution = ExecutionConfig(
            context_window=num_ctx, reasoning_mode=ReasoningMode.ENABLED if think else ReasoningMode.DISABLED,
            temperature=0.0, seed=SEED, max_output_tokens=num_predict,
            output_constraint=OutputConstraint.JSON_SCHEMA if format else OutputConstraint.UNCONSTRAINED)
        request = StreamRequest(
            family=self.target.runtime_type, endpoint=self.endpoint, model=model, messages=list(task_messages),
            execution=execution, timeout_seconds=deadline_s or timeout or self.timeout, credential=self._credential,
            artifact_root=self.target.artifact_root, projector=self.target.projector, pinned_digest=self.digest,
            declared_context=BENCHMARK_CONTEXT, tools=tools, schema=format)
        started = time.perf_counter()
        seen: list[float] = []
        try:
            result = stream_chat(request, cancel=CancelToken(), on_text=lambda _: seen.append(time.perf_counter()))
        except BackendError as exc:
            if exc.code == BACKEND_TIMEOUT and deadline_s is not None:
                raise TotalDeadlineExceeded(time.perf_counter() - started, seen[0] - started if seen else None,
                                            len(seen)) from None
            raise RuntimeCallError(exc.code) from None
        return self._entry(result, started, seen[0] if seen else None, time.perf_counter())

    @staticmethod
    def _entry(result: StreamResult, started: float, first: float | None, ended: float) -> dict[str, Any]:
        return {"content": result.content, "thinking_chars": result.thinking_chars,
                "tool_calls": list(result.tool_calls), "done_reason": result.finish,
                "ttft_s": first - started if first is not None else None, "wall_s": ended - started,
                "t_start": started, "t_first": first, "t_end": ended, "total_duration": round((ended - started) * 1e9),
                "load_duration": None, "prompt_eval_count": result.input_tokens, "eval_count": result.output_tokens,
                "prompt_eval_duration": result.counters.get("input_ns"),
                "eval_duration": result.counters.get("output_ns")}
