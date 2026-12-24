# SPDX-License-Identifier: AGPL-3.0-only
"""Local chat provider that executes ONLY under a measured execution binding.

There is no unbound request shape here: the provider is constructed from a ``BoundExecution`` and runs through
the existing compute-node adapters (Ollama, llama.cpp, or a server whose window the owner declares), which are
the one place that translates the generic ``ExecutionConfig`` into runtime request fields. The backend's echo of the requested
configuration must equal the bound one, otherwise the call is refused (``MEASURED_EXECUTION_CONFIG_NOT_APPLIED``).

A runtime that keeps failing is left alone for a while: after three dependency failures with no success between them, calls to that
endpoint are refused (``LOCAL_RUNTIME_CIRCUIT_OPEN``) until one trial call succeeds.

With ``alternatives`` one other model is tried when the first one could not answer at all. It brings its own measured
binding, the evidence names the model that failed and why, and both together stay within the timeout of the first.

With ``reservations`` the call first takes a place in this machine's waiting line, which every PADOS process shares.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import Any

from pydantic import ValidationError

from pados.compute_node.backends import (
    LLAMA_CPP_NATIVE,
    STOPPABLE_CALL,
    BackendError,
    BackendOutput,
    InferenceBackend,
    LlamaCppServerBackend,
    OllamaBackend,
)
from pados.compute_node.circuit import circuit_for
from pados.compute_node.line_stream import CancelToken
from pados.compute_node.manifest import NodeCapability
from pados.operability.stop_signal import is_watched, stop_reason
from pados.pictures.contract import Picture
from pados.providers.declared_backend import DeclaredBackend
from pados.providers.execution_binding import (
    MEASURED_EXECUTION_CONFIG_MISMATCH,
    MEASURED_EXECUTION_CONFIG_NOT_APPLIED,
    BoundExecution,
    refuse,
)
from pados.resources.capability_profile import ExecutionConfig, OutputConstraint
from pados.runtime_plane.reservations import EXCLUSIVE_ACTIVE, ReservationBook, ReservationRefused

_RUNTIME_METRICS = ("done_reason", "eval_count", "prompt_eval_count", "total_duration", "response_schema_sha256", "context_basis")
BACKEND_TIMEOUT = "BACKEND_TIMEOUT"
CIRCUIT_OPEN = "LOCAL_RUNTIME_CIRCUIT_OPEN"
_RUNTIME_DOWN = (BACKEND_TIMEOUT, "ENDPOINT_FAILURE:", "BACKEND_HTTP_5")  # every other code shows that it answered
# No answer was begun. A timeout is not here: the time of the caller is used up then, and the model may have worked.
_NO_ANSWER = (CIRCUIT_OPEN, "ENDPOINT_FAILURE:", "BACKEND_HTTP_5", "MODEL_NOT_FOUND", EXCLUSIVE_ACTIVE)
Alternatives = Callable[[BoundExecution], Iterable[BoundExecution]]


class MeasuredExecutionFailed(RuntimeError):
    """The bound call ran and failed with a stable backend code (never runtime or model text)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class MeasuredExecutionTimeout(TimeoutError):
    """The bound call exceeded ``timeout_seconds`` (mapped to the cognitive TIMEOUT failure)."""


def _backend(bound: BoundExecution) -> InferenceBackend:
    chosen = bound.selection
    if chosen is None or chosen.family == "ollama":
        return OllamaBackend("pados-chat", bound.endpoint)
    if chosen.family == LLAMA_CPP_NATIVE:
        return LlamaCppServerBackend("pados-chat", bound.endpoint, artifact_root=chosen.artifact_root,
                                     projector=chosen.projector, pinned_digests={bound.runtime_ref: bound.manifest_digest})
    return DeclaredBackend(bound)


class MeasuredChatProvider:
    def __init__(self, bound: BoundExecution, *, backend: InferenceBackend | None = None,
                 reservations: ReservationBook | None = None, alternatives: Alternatives | None = None,
                 fallback_from: Mapping[str, Any] | None = None, chosen_by: str | None = None,
                 pictures: tuple[Picture, ...] = ()) -> None:
        self.bound = bound
        self.pictures = pictures
        self.backend: InferenceBackend = backend or _backend(bound)
        self.reservations = reservations
        self._alternatives = alternatives
        self._origin: dict[str, Any] = {**({"fallback_from": dict(fallback_from)} if fallback_from else {}),
                                        **({"chosen_by": chosen_by} if chosen_by else {})}
        self.last_evidence: dict[str, Any] | None = None

    def _item(self, prompt: str, response_schema: Mapping[str, Any] | None) -> dict[str, Any]:
        constrained = self.bound.execution.output_constraint is OutputConstraint.JSON_SCHEMA
        if constrained != bool(response_schema):  # never send unconstrained what was measured constrained
            raise refuse(MEASURED_EXECUTION_CONFIG_MISMATCH, ("output_constraint",))
        return {"messages": [{"role": "user", "content": prompt}],
                "response_schema": dict(response_schema) if response_schema else None,
                **({"pictures": self.pictures} if self.pictures else {})}

    def _verify_applied(self, runtime: Mapping[str, Any]) -> None:
        try:
            requested = ExecutionConfig.model_validate(runtime.get("execution_requested"))
        except ValidationError:
            raise refuse(MEASURED_EXECUTION_CONFIG_NOT_APPLIED) from None
        if requested != self.bound.execution:
            raise refuse(MEASURED_EXECUTION_CONFIG_NOT_APPLIED)

    def _run(self, item: dict[str, Any], cancel: CancelToken) -> BackendOutput:
        def run() -> BackendOutput:
            if cancel.cancelled:  # the caller gave up while this waited
                raise BackendError(cancel.reason or BACKEND_TIMEOUT)
            STOPPABLE_CALL.set(cancel if is_watched() else None)  # this thread's own copy of the context
            return self.backend.run(NodeCapability.LOCAL_INFERENCE, self.bound.runtime_ref, item,
                                    max_output_tokens=self.bound.execution.max_output_tokens,
                                    timeout_seconds=float(self.bound.timeout_seconds), execution=self.bound.execution)

        if self.reservations is None:
            return run()
        from pados.runtime_plane.capacity import demand_of  # local import: the runtime plane builds on this package

        try:
            with self.reservations.reserve(demand_of(self.bound, self.bound.intent.value), cancel,
                                           wait_seconds=float(self.bound.timeout_seconds)):
                return run()
        except ReservationRefused as exc:
            raise BackendError(exc.code) from None

    def _evidence(self) -> dict[str, Any]:
        shown = {"pictures": [item.sha256 for item in self.pictures]} if self.pictures else {}
        return {**self.bound.evidence(), **self._origin, **shown}

    def _switch(self, code: str, seconds_left: int) -> bool:
        """Take the next suitable model, if there is one and time is left for it."""
        if self._alternatives is None or seconds_left < 1 or not code.startswith(_NO_ANSWER):
            return False
        failed, other = self.bound, next(iter(self._alternatives(self.bound)), None)
        if other is None:
            return False
        self._alternatives = None  # one other model, never a tour through all of them
        self._origin = {**self._origin, "fallback_from": {"model": failed.runtime_ref, "model_ref": failed.model_ref,
                                                          "code": code}}
        self.bound = replace(other, timeout_seconds=min(other.timeout_seconds, seconds_left))
        self.backend = _backend(self.bound)
        return True

    async def chat(self, prompt: str, *, response_schema: Mapping[str, Any] | None = None) -> str:
        started, seconds = time.monotonic(), self.bound.timeout_seconds
        try:
            return await self._chat(prompt, response_schema)
        except MeasuredExecutionFailed as exc:
            left = int(seconds - (time.monotonic() - started))
            if not await asyncio.to_thread(self._switch, exc.code, left):
                raise
        return await self._chat(prompt, response_schema)

    async def _chat(self, prompt: str, response_schema: Mapping[str, Any] | None) -> str:
        item = self._item(prompt, response_schema)
        self.last_evidence = None
        circuit = circuit_for(f"local:{self.bound.endpoint}")
        if not circuit.acquire():
            self.last_evidence = {**self._evidence(), "error_code": CIRCUIT_OPEN}
            raise MeasuredExecutionFailed(CIRCUIT_OPEN)
        cancel = CancelToken()
        try:
            output = await asyncio.to_thread(self._run, item, cancel)
        except BackendError as exc:
            (circuit.record_failure if exc.code.startswith(_RUNTIME_DOWN) else circuit.record_neutral)(exc.code)
            self.last_evidence = {**self._evidence(), "error_code": exc.code, "runtime": dict(exc.detail)}
            if exc.code == BACKEND_TIMEOUT:
                raise MeasuredExecutionTimeout(exc.code) from None
            raise MeasuredExecutionFailed(exc.code) from None
        except BaseException:
            cancel.cancel()
            # Both also end a trial call, which would otherwise block all later ones. A person's cancel says nothing
            # about the runtime.
            (circuit.record_failure if stop_reason() is None else circuit.record_neutral)("CALL_ABORTED")
            raise
        circuit.record_success()
        self._verify_applied(output.runtime)
        metrics = {key: output.runtime[key] for key in _RUNTIME_METRICS if key in output.runtime}
        self.last_evidence = {**self._evidence(), "runtime": metrics}
        return output.content

    async def healthcheck(self) -> dict[str, str]:
        healthy = await asyncio.to_thread(self.backend.health)
        return {"status": "ok" if healthy else "unavailable", "provider": "measured-local"}

    async def estimate_context(self, prompt: str) -> int:
        return max(1, len(prompt.split()))
