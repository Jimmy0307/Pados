# SPDX-License-Identifier: AGPL-3.0-only
"""One answer being written: a thread calls the model, a second one saves what arrived and looks for a stop.

The saved row is the truth. The text in memory is only a faster copy for readers in the same process, so a reload, a
second tab or a restart all see the same state. If this process ends, the row still says STREAMING with an owner that
no longer exists, and the next reader marks it INTERRUPTED.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.chat import citations, store
from pados.chat.continuation import SUMMARY
from pados.chat.prompt import Prompt, QuestionTooLong
from pados.compute_node.line_stream import BACKEND_TIMEOUT, CANCELLED, CancelToken
from pados.logging_config import get_logger
from pados.runtime_plane.calls import CIRCUIT_OPEN, CallFailed, CallResult, run_call
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.reservations import ReservationBook
from pados.runtime_plane.spending_guard import ApprovedCost, SpendingGuard
from pados.runtime_plane.tokens import estimate_tokens
from pados.runtime_plane.usage import ESTIMATED, Quantity, UsageRecord, record_usage

_LOG = get_logger("pados.chat")
SAVE_SECONDS = 0.25
MAX_ANSWER_CHARS = 200_000
PURPOSE, SUMMARY_PURPOSE = "CHAT", "CHAT_SUMMARY"
SOURCES_CHANGED = "CHAT_SOURCES_CHANGED"
# Only when the chosen model could not answer at all. A refusal of policy or a stop never leads to another model.
_FALLBACK = (CIRCUIT_OPEN, BACKEND_TIMEOUT, "ENDPOINT_FAILURE:", "BACKEND_HTTP_5", "MODEL_NOT_FOUND")
SessionFactory = Callable[[], AbstractContextManager[Session]]


def purpose_of(context: Mapping[str, Any]) -> str:
    """What usage records call this answer."""
    return SUMMARY_PURPOSE if context.get("kind") == SUMMARY else PURPOSE


@dataclass
class Generation:
    """The live copy of one answer."""

    message_id: str
    project_id: str
    plan: CallPlan
    prompt: Prompt
    rebuild: Callable[[CallPlan], Prompt]
    fallbacks: Callable[[CallPlan], Iterable[CallPlan]]
    sessions: SessionFactory
    book: ReservationBook
    permitted: Callable[[str, CallPlan, Prompt], bool]
    spending: SpendingGuard
    approved: ApprovedCost | None = None  # what a person agreed to pay, when the call needed an approval
    cancel: CancelToken = field(default_factory=CancelToken)
    state: str = "QUEUED"
    done: threading.Event = field(default_factory=threading.Event)
    _pieces: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _started: float | None = None
    _sent: bool = False  # a request left for the model; having a place in the queue is not a call
    _size: int = 0

    @property
    def text(self) -> str:
        with self._lock:
            return "".join(self._pieces)

    def _append(self, piece: str) -> None:
        with self._lock:
            self._pieces.append(piece)
            self._size += len(piece)
        if self._size > MAX_ANSWER_CHARS:
            self.cancel.cancel("ANSWER_TOO_LARGE")

    def _begin(self) -> None:
        self.state, self._started = "STREAMING", time.monotonic()

    def _check(self) -> None:
        if not self.permitted(self.project_id, self.plan, self.prompt):
            raise CallFailed(SOURCES_CHANGED)

    def _mark_sent(self) -> None:
        self._sent = True

    def start(self) -> None:
        threading.Thread(target=self._run, name="pados-chat", daemon=True).start()

    def _run(self) -> None:
        saver = threading.Thread(target=self._save_loop, name="pados-chat-save", daemon=True)
        saver.start()
        result, code = None, None
        try:
            result = self._call()
        except CallFailed as exc:
            code = exc.code
        except Exception as exc:  # noqa: BLE001 - a thread has no caller; the answer must not stay "in progress"
            _LOG.error("chat.failed", message_id=self.message_id, error=type(exc).__name__)
            code = "CHAT_INTERNAL_ERROR"
        self.done.set()
        saver.join(10)
        self._finish(result, code)

    def _call(self) -> CallResult:
        try:
            return self._attempt()
        except CallFailed as exc:
            if self.text or self.cancel.cancelled or not exc.code.startswith(_FALLBACK):
                raise
            other = self._other()
            if other is None:
                raise
            failed = self.plan
            self._record_usage(None, exc.code)
            self.plan, self.state, self._started, self._sent = other, "QUEUED", None, False
            shown = {**other.view(), "fallback_from": {"model": failed.model, "code": exc.code}}
            with self.sessions() as session:
                store.switch_model(session, self.message_id, model=shown, context=self.prompt.context)
        return self._attempt()

    def _other(self) -> CallPlan | None:
        """The most suitable other model whose window can hold the question. Its prompt replaces the present one."""
        for other in self.fallbacks(self.plan):
            try:
                self.prompt = self.rebuild(other)
            except QuestionTooLong:
                continue
            return other
        return None

    def _attempt(self) -> CallResult:
        return run_call(self.plan, self.prompt.messages, book=self.book, cancel=self.cancel,
                        purpose=purpose_of(self.prompt.context),
                        call_id=self.message_id, on_start=self._begin, on_text=self._append,
                        on_sent=self._mark_sent, before_send=self._check, spending=self.spending,
                        pictures=self.prompt.pictures, approved=self.approved)

    def _save_loop(self) -> None:
        saved: tuple[str, str] | None = None
        while not self.done.wait(SAVE_SECONDS):
            now = (self.state, self.text)
            try:
                with self.sessions() as session:
                    stop = store.progress(session, self.message_id, state=now[0], content=now[1])
            except SQLAlchemyError as exc:  # a lost connection must not lose the answer; the next save may work
                if saved != now:
                    _LOG.warning("chat.not_saved", message_id=self.message_id, error=type(exc).__name__)
                saved = now
                continue
            if stop:
                self.cancel.cancel(CANCELLED)

    def _outcome(self, result: CallResult | None, code: str | None) -> tuple[str, str | None]:
        if result is not None:
            if not self.text.strip():
                return "FAILED", "EMPTY_COMPLETION"
            return ("TRUNCATED", "OUTPUT_LIMIT") if result.truncated else ("COMPLETE", None)
        return ("CANCELLED", None) if code == CANCELLED else ("FAILED", code)

    def _finish(self, result: CallResult | None, code: str | None) -> None:
        state, error = self._outcome(result, code)
        content = self.text
        for attempt in range(3):
            try:
                with self.sessions() as session:
                    store.finish(session, self.message_id, state=state, content=content, error_code=error,
                                 citations=citations.resolve(content, self.prompt.context["sources"]))
                break
            except SQLAlchemyError as exc:
                _LOG.error("chat.not_finished", message_id=self.message_id, attempt=attempt, error=type(exc).__name__)
                time.sleep(1.0)
        self._record_usage(result, error or code)
        self.state = state

    def _record_usage(self, result: CallResult | None, code: str | None) -> None:
        if self._started is None or not self._sent:
            return  # the call never reached a model, so nothing was used
        elapsed = result.duration_ms if result else round((time.monotonic() - self._started) * 1000)
        text = self.text
        answered = result is not None or bool(text)  # without any answer nobody knows what was used: no estimate
        outcome = "SUCCEEDED" if result and text.strip() else "CANCELLED" if code == CANCELLED else \
            "TIMED_OUT" if code == BACKEND_TIMEOUT else "FAILED"
        record = UsageRecord(
            self.plan.provider.provider_id, self.plan.provider.kind, self.plan.model, self.plan.model_ref,
            self.project_id, purpose_of(self.prompt.context), outcome, None if outcome == "SUCCEEDED" else code,
            Quantity.of(result.input_tokens if result else None, self.prompt.estimated_tokens if answered else None),
            Quantity.of(result.output_tokens if result else None, estimate_tokens(text) if answered else None),
            Quantity.of(elapsed), chat_message_id=self.message_id)
        try:
            with self.sessions() as session:
                record_usage(session, record)
        except SQLAlchemyError as exc:
            _LOG.warning("usage.not_recorded", message_id=self.message_id, error=type(exc).__name__)


def record_lost_call(session: Session, message_id: str, *, project_id: str, model: dict[str, Any],
                     context: dict[str, Any]) -> None:
    """A call whose process ended had begun to answer. How much it used in the end is unknown, and says so."""
    record_usage(session, UsageRecord(
        model["provider_id"], model["provider_kind"], model["model"], model["model_ref"], project_id,
        purpose_of(context), "FAILED", "PROCESS_ENDED", Quantity(context.get("estimated_input_tokens"), ESTIMATED),
        chat_message_id=message_id))
