# SPDX-License-Identifier: AGPL-3.0-only
"""One governed call: its place, bounded retry, the circuit, cancellation and release after every ending."""
from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pados.compute_node.circuit import circuit_for, reset_circuits
from pados.compute_node.line_stream import CancelToken
from pados.runtime_plane import calls
from pados.runtime_plane.calls import CallFailed, CallResult, run_call
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.reservations import Demand, ReservationBook, ReservationRefused
from tests.runtime_plane.fake_runtime import FakeRuntime
from tests.runtime_plane.plane_support import book_in, plan_for

ASK = [{"role": "user", "content": "hi"}]


@pytest.fixture(autouse=True)
def _circuits() -> Iterator[None]:
    reset_circuits()
    yield
    reset_circuits()


def call(plan: CallPlan, book: ReservationBook, seen: list[str], cancel: CancelToken | None = None) -> CallResult:
    return run_call(plan, ASK, book=book, cancel=cancel or CancelToken(), purpose="CHAT", call_id="call-1",
                    on_start=lambda: None, on_text=seen.append)


def refused(*args: Any) -> str:
    with pytest.raises(CallFailed) as failed:
        call(*args)
    return failed.value.code


def test_a_call_returns_the_runtimes_counts_and_gives_its_place_back(tmp_path: Path) -> None:
    seen: list[str] = []
    book = book_in(tmp_path)
    with FakeRuntime() as runtime:
        result = call(plan_for(runtime), book, seen)
    assert "".join(seen) == "Hello world" and (result.input_tokens, result.output_tokens) == (7, 2)
    assert result.truncated is False and book.snapshot() == ()


def test_one_retry_before_any_text_and_no_more(tmp_path: Path) -> None:
    with FakeRuntime(failures=1) as runtime:
        assert call(plan_for(runtime), book_in(tmp_path), []).finish == "stop"
        assert len(runtime.requests) == 2
    with FakeRuntime(failures=9) as runtime:
        assert refused(plan_for(runtime), book_in(tmp_path), []) == "BACKEND_HTTP_503"
        assert len(runtime.requests) == calls.RETRY.max_attempts == 2


def test_no_second_beginning_after_text_appeared(tmp_path: Path) -> None:
    seen: list[str] = []
    with FakeRuntime(cut=True) as runtime:
        refused(plan_for(runtime), book_in(tmp_path), seen)
        assert len(runtime.requests) == 1 and "".join(seen) == "Hello world"


def test_an_open_circuit_refuses_without_calling(tmp_path: Path) -> None:
    with FakeRuntime(failures=99) as runtime:
        plan, book = plan_for(runtime), book_in(tmp_path)
        codes = [refused(plan, book, []) for _ in range(6)]
        sent = len(runtime.requests)
        assert codes[-1] == calls.CIRCUIT_OPEN and refused(plan, book, []) == calls.CIRCUIT_OPEN
        assert len(runtime.requests) == sent and book.snapshot() == ()


def test_cancel_stops_the_runtime_and_frees_the_place(tmp_path: Path) -> None:
    book, cancel, seen = book_in(tmp_path), CancelToken(), []
    with FakeRuntime(pieces=("x",) * 400, delay=0.05) as runtime:
        threading.Timer(0.5, cancel.cancel).start()
        assert refused(plan_for(runtime), book, seen, cancel) == "CANCELLED"
        assert runtime.client_left.wait(5) and 0 < len(seen) < 100
    assert book.snapshot() == ()


def test_the_configured_timeout_ends_a_call_and_is_not_retried(tmp_path: Path) -> None:
    with FakeRuntime(silent_seconds=30) as runtime:
        assert refused(plan_for(runtime, timeout=1), book_in(tmp_path), []) == "BACKEND_TIMEOUT"
        assert len(runtime.requests) == 1


def test_a_timeout_leaves_the_callers_token_free_for_another_model(tmp_path: Path) -> None:
    cancel = CancelToken()
    with FakeRuntime(silent_seconds=30) as silent, FakeRuntime() as other:
        assert refused(plan_for(silent, timeout=1), book_in(tmp_path), [], cancel) == "BACKEND_TIMEOUT"
        assert not cancel.cancelled
        assert call(plan_for(other), book_in(tmp_path), [], cancel).output_tokens is not None


def test_stopping_a_trial_call_does_not_declare_the_runtime_healthy(tmp_path: Path) -> None:
    cancel = CancelToken()
    with FakeRuntime(silent_seconds=30) as runtime:
        breaker = circuit_for(f"local:{runtime.url}")
        for _ in range(breaker.failure_threshold):
            breaker.record_failure("BACKEND_TIMEOUT")
        breaker._opened_at = -1e9  # the waiting time is over
        threading.Timer(0.5, cancel.cancel).start()
        assert refused(plan_for(runtime), book_in(tmp_path), [], cancel) == "CANCELLED"
        assert breaker.snapshot()["state"] == "HALF_OPEN" and breaker.acquire()


def test_a_full_queue_refuses_with_its_reason(tmp_path: Path) -> None:
    book, leave = book_in(tmp_path, per_gpu=1, queue_length=1), CancelToken()

    def wait_in_line() -> None:
        with contextlib.suppress(ReservationRefused), book.reserve(Demand("second", "m", "CHAT", hold_seconds=30), leave):
            pass

    with FakeRuntime() as runtime, book.reserve(Demand("first", "m", "CHAT", hold_seconds=30), CancelToken()):
        waiting = threading.Thread(target=wait_in_line)
        waiting.start()
        while len(book.snapshot()) < 2:
            time.sleep(0.02)
        assert refused(plan_for(runtime), book, []) == "MODEL_QUEUE_FULL"
        assert runtime.requests == []
        leave.cancel()
        waiting.join(5)
    assert book.snapshot() == ()


def test_a_measurement_shares_the_gpu_with_nobody(tmp_path: Path) -> None:
    book = book_in(tmp_path, per_gpu=4, wait_seconds=0.3)
    alone = Demand("a", "m", "MEASUREMENT", hold_seconds=30, exclusive=True)
    with FakeRuntime() as runtime:
        with book.reserve(alone, CancelToken()):
            assert refused(plan_for(runtime), book, []) == "MODEL_QUEUE_TIMEOUT"
        with book.reserve(Demand("b", "m", "CHAT", hold_seconds=30), CancelToken()):
            assert call(plan_for(runtime), book, []).finish == "stop"  # ordinary calls may share


def test_a_missing_key_is_named_and_nothing_is_sent(tmp_path: Path) -> None:
    from dataclasses import replace

    with FakeRuntime() as runtime:
        plan = plan_for(runtime, kind="openai_compatible")
        assert plan.bound is not None and plan.bound.selection is not None
        chosen = replace(plan.bound.selection, auth_ref="secretref://env/PADOS_TEST_UNSET_KEY")
        assert refused(replace(plan, bound=replace(plan.bound, selection=chosen)), book_in(tmp_path), []) \
            == calls.CREDENTIAL_MISSING
        assert runtime.requests == []


def sent_by(plan: CallPlan, book: ReservationBook, cancel: CancelToken | None = None) -> int:
    """How many times the call said that a request left for the model."""
    marks: list[str] = []
    with contextlib.suppress(CallFailed):
        run_call(plan, ASK, book=book, cancel=cancel or CancelToken(), purpose="CHAT", call_id="call-1",
                 on_start=lambda: None, on_text=lambda _: None, on_sent=lambda: marks.append("sent"))
    return len(marks)


def test_a_call_says_that_it_was_sent_only_when_a_request_left(tmp_path: Path) -> None:
    book = book_in(tmp_path)
    with FakeRuntime() as runtime:
        plan = plan_for(runtime)
        assert sent_by(plan, book) == 1
    assert sent_by(plan, book) == 0  # nothing listens there any more
    breaker = circuit_for(f"local:{runtime.url}")
    while breaker.acquire():
        breaker.record_failure("BACKEND_TIMEOUT")
    assert sent_by(plan, book) == 0
    with FakeRuntime(status=500) as broken:
        assert sent_by(plan_for(broken), book) == calls.RETRY.max_attempts  # it left, and no answer came


def test_a_missing_key_sends_nothing(tmp_path: Path) -> None:
    from dataclasses import replace

    with FakeRuntime() as runtime:
        plan = plan_for(runtime, kind="openai_compatible")
        assert plan.bound is not None and plan.bound.selection is not None
        chosen = replace(plan.bound.selection, auth_ref="secretref://env/PADOS_TEST_UNSET_KEY")
        assert sent_by(replace(plan, bound=replace(plan.bound, selection=chosen)), book_in(tmp_path)) == 0


def test_permission_is_asked_before_every_request_also_before_a_retry(tmp_path: Path) -> None:
    asked: list[int] = []

    def permitted() -> None:
        asked.append(1)
        if len(asked) == 2:
            raise CallFailed("CHAT_SOURCES_CHANGED")

    book = book_in(tmp_path)
    with FakeRuntime(failures=1) as runtime, pytest.raises(CallFailed, match="CHAT_SOURCES_CHANGED"):
        run_call(plan_for(runtime), ASK, book=book, cancel=CancelToken(), purpose="CHAT", call_id="call-1",
                 on_start=lambda: None, on_text=lambda _: None, before_send=permitted)
    assert len(runtime.requests) == 1 and book.snapshot() == ()
