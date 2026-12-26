# SPDX-License-Identifier: AGPL-3.0-only
"""One governed model call: capacity, circuit, bounded retry, streaming and cancellation around an existing adapter.

A call is retried at most once and only when the runtime failed before the first piece of text. After text appeared, a
second attempt would show the reader two different beginnings, so the failure is reported instead.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from pados.compute_node.backends import BackendError
from pados.compute_node.circuit import circuit_for
from pados.compute_node.line_stream import BACKEND_TIMEOUT, CANCELLED, CancelToken
from pados.compute_node.streaming import StreamRequest, StreamResult, stream_chat
from pados.enterprise.key_store import ProviderKeyResolver
from pados.operability.resilience import RetryPolicy, retry_call
from pados.pictures.contract import Picture
from pados.runtime_plane.capacity import demand_of
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.reservations import Demand, ReservationBook, ReservationRefused
from pados.runtime_plane.spending import SpendingRefused
from pados.runtime_plane.spending_guard import ApprovedCost, SpendingGuard

CIRCUIT_OPEN = "LOCAL_RUNTIME_CIRCUIT_OPEN"
CREDENTIAL_MISSING = "PROVIDER_KEY_NOT_SET"
NO_SPENDING_CHECK = "SPENDING_CHECK_MISSING"
RETRY = RetryPolicy(max_attempts=2, base_delay_s=0.5, max_delay_s=2.0)
_DOWN = (BACKEND_TIMEOUT, "ENDPOINT_FAILURE:", "BACKEND_HTTP_5")  # the runtime itself failed
_RETRYABLE = ("ENDPOINT_FAILURE:", "BACKEND_HTTP_5")
Messages = list[dict[str, str]]
Pictures = tuple[Picture, ...]


class CallFailed(Exception):
    """A closed code; never runtime or model text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CallResult:
    finish: str | None
    truncated: bool
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int
    queued_ms: int
    context_basis: str


@dataclass
class _Watch:
    """Whether any text was shown yet."""

    on_text: Callable[[str], None]
    seen: bool = False

    def __call__(self, piece: str) -> None:
        self.seen = True
        self.on_text(piece)


def _request(plan: CallPlan, messages: Messages, pictures: Pictures) -> StreamRequest:
    bound = plan.bound
    assert bound is not None and bound.selection is not None
    item, credential = plan.provider, None
    if bound.selection.auth_ref is not None:
        credential = ProviderKeyResolver(bound.endpoint).resolve(bound.selection.auth_ref)
        if credential is None:
            raise CallFailed(CREDENTIAL_MISSING)
    execution = bound.execution.model_copy(update={"max_output_tokens": plan.max_output_tokens})
    return StreamRequest(family=item.kind, endpoint=bound.endpoint, model=bound.runtime_ref, messages=messages,
                         execution=execution, timeout_seconds=float(bound.timeout_seconds), credential=credential,
                         artifact_root=bound.selection.artifact_root, projector=bound.selection.projector,
                         pinned_digest=bound.manifest_digest,
                         declared_context=bound.selection.declared_context, pictures=pictures)


def _nothing() -> None:
    return None


def _attempt(request: StreamRequest, cancel: CancelToken, on_text: _Watch, on_sent: Callable[[], None],
             before_send: Callable[[], None]) -> StreamResult:
    before_send()  # also before a retry, which may come minutes later
    circuit = circuit_for(f"local:{request.endpoint}")
    if not circuit.acquire():
        raise BackendError(CIRCUIT_OPEN)
    try:
        result = stream_chat(request, cancel=cancel, on_text=on_text, on_sent=on_sent)
    except BackendError as exc:
        if exc.code.startswith(_DOWN):
            circuit.record_failure(exc.code)
        elif cancel.cancelled:
            circuit.release()
        else:
            circuit.record_neutral(exc.code)
        raise
    except BaseException:
        circuit.record_failure("CALL_ABORTED")
        raise
    circuit.record_success()
    return result


def _stream(request: StreamRequest, cancel: CancelToken, on_text: _Watch, on_sent: Callable[[], None],
            before_send: Callable[[], None]) -> StreamResult:

    def retryable(exc: BaseException) -> bool:
        return isinstance(exc, BackendError) and exc.code.startswith(_RETRYABLE) and not on_text.seen \
            and not cancel.cancelled

    def pause(seconds: float) -> None:
        cancel.wait(seconds)

    return retry_call(lambda: _attempt(request, cancel, on_text, on_sent, before_send), operation="runtime.chat", policy=RETRY,
                      retryable=retryable, sleep=pause)


def _gateway(plan: CallPlan, messages: Messages, on_text: _Watch, key: str, on_sent: Callable[[], None],
             before_send: Callable[[], None], spending: SpendingGuard | None, pictures: Pictures, cancel: CancelToken,
             approved: ApprovedCost | None) -> StreamResult:
    """The gateway adapter retries by its own contract and answers in one piece. An attempt that left cannot be stopped;
    a stop ends the wait before a retry, and no further attempt leaves."""
    assert plan.gateway is not None
    if spending is None:  # a caller that forgot the limit must not be able to spend
        raise CallFailed(NO_SPENDING_CHECK)

    def ready() -> None:
        before_send()
        if cancel.cancelled:
            raise CallFailed(cancel.reason or CANCELLED)

    def pause(seconds: float) -> None:
        cancel.wait(seconds)

    output = spending.run(plan.gateway, plan.provider.provider_id, plan.model, messages,
                          max_output=plan.max_output_tokens, classification=plan.classification, idempotency_key=key,
                          on_sent=on_sent, before_send=ready, pictures=pictures, pause=pause, approved=approved)
    on_text(output.content)
    usage = output.runtime.get("usage") or {}
    return StreamResult(output.content, "length" if output.runtime.get("truncated") else "stop",
                        usage.get("prompt_tokens"), usage.get("completion_tokens"), "NOT_VERIFIED")


def _demand(plan: CallPlan, purpose: str) -> Demand:
    if plan.bound is not None:
        return replace(demand_of(plan.bound, purpose, attempts=RETRY.max_attempts),
                       per_provider=plan.provider.limits.max_concurrent_calls)
    assert plan.gateway is not None
    contract = plan.gateway.contract
    return Demand(plan.provider.provider_id, plan.model, purpose, gpu=None,
                  hold_seconds=contract.timeouts.read_seconds * contract.retry.max_attempts,
                  per_provider=plan.provider.limits.max_concurrent_calls)


def run_call(plan: CallPlan, messages: Messages, *, book: ReservationBook, cancel: CancelToken, purpose: str,
             call_id: str, on_start: Callable[[], None], on_text: Callable[[str], None],
             on_sent: Callable[[], None] = _nothing, before_send: Callable[[], None] = _nothing,
             spending: SpendingGuard | None = None, pictures: Pictures = (),
             approved: ApprovedCost | None = None) -> CallResult:
    """Make the call. ``on_start`` runs once the call has its place, ``on_sent`` whenever a request has left for the
    model: having a place is not a call yet. ``before_send`` may still refuse by raising ``CallFailed``.
    ``spending`` is required for a gateway; ``approved`` is the cost a person agreed to, when one was asked.
    Raises ``CallFailed``."""
    queued = time.monotonic()
    watch = _Watch(on_text)
    try:
        with book.reserve(_demand(plan, purpose), cancel):
            on_start()
            started = time.monotonic()
            result = _stream(_request(plan, messages, pictures), cancel, watch, on_sent, before_send) \
                if plan.bound is not None \
                else _gateway(plan, messages, watch, call_id, on_sent, before_send, spending, pictures, cancel, approved)
            if cancel.reason == CANCELLED:
                raise CallFailed(CANCELLED)
            ended = time.monotonic()
    except (BackendError, ReservationRefused, SpendingRefused) as exc:
        raise CallFailed(exc.code) from None
    return CallResult(result.finish, result.finish == "length", result.input_tokens, result.output_tokens,
                      round((ended - started) * 1000), round((started - queued) * 1000), result.context_basis)
