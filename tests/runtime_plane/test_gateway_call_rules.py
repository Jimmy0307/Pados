# SPDX-License-Identifier: AGPL-3.0-only
"""What holds before EVERY attempt of a gateway call: the stop of a person, the price they agreed to, and the money
that an earlier attempt may have cost."""
from __future__ import annotations

import threading
import time
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import httpx
import pytest

from pados.compute_node.circuit import reset_circuits
from pados.compute_node.gateway import MAX_RESPONSE_BYTES, AttemptRecorder, GatewayBackend
from pados.compute_node.gateway_contract import parse_gateway_contract
from pados.compute_node.gateway_values import finish_word
from pados.compute_node.line_stream import CancelToken
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.providers.setup import parse_settings
from pados.runtime_plane.calls import CallFailed, run_call
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.spending import SpendingLedger, view
from pados.runtime_plane.spending_guard import ApprovedCost, Rate, SpendingGuard, most_input_tokens
from tests.compute_node.gateway_support import KEY_ENV, sim_contract, sim_key
from tests.runtime_plane.plane_support import book_in

QUESTION = [{"role": "user", "content": "why?"}]
OUTPUT = 32
Reply = Callable[[httpx.Request], httpx.Response]


class _Rows:
    def execute(self, *_: object) -> None:
        return None


@contextmanager
def _no_database() -> Iterator[Any]:
    yield _Rows()


class Guard(SpendingGuard):
    """The real guard with a price that the test can change."""

    def __init__(self, folder: Path, price: int) -> None:
        super().__init__(Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(folder / "providers.json")), _no_database,
                         ledger=SpendingLedger(folder / "spending.json"))
        self.price: Rate | None = self.at(price)

    @staticmethod
    def at(price: int, currency: str = "USD") -> Rate:
        return Rate(currency, D(price * 1_000_000), D(price * 1_000_000))  # so many units of money per token

    def rate(self, provider_id: str, model: str) -> Rate | None:
        return self.price

    def _take_over(self, provider_id: str) -> None:
        return None

    def row(self) -> dict[str, Any]:
        found = [item for item in view(self.ledger.read(), self.ledger.month()) if item["provider_id"] == "gw"]
        return dict(found[0]) if found else {"measured": "0", "unknown": "0", "held": "0"}


def answered(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"served_model": "sim-small", "result": {"text": "Because."}, "stop": "end",
                                     "usage": {"in": 2, "out": 1}})


def lost(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("synthetic", request=request)


def no_network(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("synthetic", request=request)


def busy(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, headers={"retry-after": "1.5"}, json={})


class Call:
    def __init__(self, folder: Path, *replies: Reply, price: int = 1) -> None:
        self.guard, self.seen = Guard(folder, price), 0
        self.cancel, self.folder = CancelToken(), folder
        self.replies = replies
        contract = parse_gateway_contract(sim_contract(
            "https://gateway.example", idempotency={"header_name": "Idempotency-Key", "honoured": True},
            circuit={"failure_threshold": 9, "open_seconds": 1}))
        backend = GatewayBackend("gw", contract=contract, recorder=AttemptRecorder(folder / "receipts"),
                                 client_factory=lambda timeout: httpx.Client(transport=httpx.MockTransport(self.reply)))
        item = parse_settings({"provider_id": "gw", "kind": "enterprise_gateway", "enabled": True,
                               "contract_path": str(folder / "gateway.json"), "project_ids": ["*"]})
        self.plan = CallPlan(item, "sim-small", "ref", 4096, OUTPUT, DataClassification.INTERNAL, gateway=backend)

    def reply(self, request: httpx.Request) -> httpx.Response:
        self.seen += 1
        return self.replies[min(self.seen, len(self.replies)) - 1](request)

    def run(self, before_send: Callable[[], None] = lambda: None, approved: ApprovedCost | None = None) -> str:
        text: list[str] = []
        run_call(self.plan, QUESTION, book=book_in(self.folder), cancel=self.cancel, purpose="CHAT", call_id="c-1",
                 on_start=lambda: None, on_text=text.append, before_send=before_send, spending=self.guard, approved=approved)
        return "".join(text)

    def refused(self, **values: Any) -> str:
        with pytest.raises(CallFailed) as caught:
            self.run(**values)
        return caught.value.code


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(KEY_ENV, sim_key())
    reset_circuits()
    yield
    reset_circuits()


def most(price: int) -> D:
    return D((most_input_tokens(QUESTION) + OUTPUT) * price)


# --- money of earlier attempts ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("end", [no_network, busy])
def test_an_attempt_that_may_have_been_charged_stays_counted_whatever_the_next_one_says(tmp_path: Path, end: Reply) -> None:
    call = Call(tmp_path, lost, end)
    call.plan.gateway._sleep = lambda _: None  # type: ignore[union-attr]
    call.cancel.wait = lambda _: False  # type: ignore[method-assign]
    call.refused()
    assert call.seen == 3
    row = call.guard.row()
    assert (row["unknown"], row["held"]) == (format(most(1), "f"), "0")  # the lost one, and only that


def test_a_refusal_before_an_answer_costs_nothing(tmp_path: Path) -> None:
    call = Call(tmp_path, busy, answered)
    call.cancel.wait = lambda _: False  # type: ignore[method-assign]
    assert call.run() == "Because."
    row = call.guard.row()
    assert (row["measured"], row["unknown"], row["held"]) == ("3", "0", "0")


# --- the price that a person agreed to --------------------------------------------------------------------------------
def test_a_price_that_rose_after_the_approval_stops_the_call_before_it_leaves(tmp_path: Path) -> None:
    call = Call(tmp_path, answered)
    agreed = ApprovedCost(most(1), "USD")
    call.guard.price = Guard.at(2)
    assert call.refused(approved=agreed) == "CLOUD_OFFER_CHANGED"
    assert call.seen == 0 and call.guard.row()["held"] == "0"


def test_a_price_that_rose_between_two_attempts_stops_the_second(tmp_path: Path) -> None:
    call = Call(tmp_path, busy, answered)

    def waited(_: float) -> bool:
        call.guard.price = Guard.at(2)
        return False

    call.cancel.wait = waited  # type: ignore[method-assign]
    assert call.refused(approved=ApprovedCost(most(1), "USD")) == "CLOUD_OFFER_CHANGED"
    assert call.seen == 1 and call.guard.row()["held"] == "0"


@pytest.mark.parametrize(("now", "goes"), [(Guard.at(1), True), (Guard.at(2), True), (Guard.at(1, "EUR"), False), (None, False)])
def test_only_the_same_or_a_lower_price_in_the_same_currency_is_the_agreed_one(tmp_path: Path, now: Rate | None,
                                                                              goes: bool) -> None:
    call = Call(tmp_path, answered)
    call.guard.price = now
    agreed = ApprovedCost(most(2), "USD")
    assert (call.run(approved=agreed) == "Because.") if goes else (call.refused(approved=agreed) == "CLOUD_OFFER_CHANGED")


def test_an_agreed_unknown_cost_stays_agreed_while_it_is_unknown(tmp_path: Path) -> None:
    call = Call(tmp_path, answered)
    call.guard.price = None
    assert call.run(approved=ApprovedCost(None, None)) == "Because."
    call.guard.price = Guard.at(1)
    assert call.refused(approved=ApprovedCost(None, None)) == "CLOUD_OFFER_CHANGED"


# --- a stop -----------------------------------------------------------------------------------------------------------
def test_a_stop_while_the_retry_waits_ends_the_call_at_once_and_sends_nothing_more(tmp_path: Path) -> None:
    call = Call(tmp_path, busy, answered)
    threading.Timer(0.2, call.cancel.cancel).start()
    started = time.monotonic()
    assert call.refused() == "CANCELLED"
    assert call.seen == 1 and time.monotonic() - started < 1.2  # the gateway asked for 1.5 seconds


def test_a_stop_before_the_first_attempt_sends_nothing(tmp_path: Path) -> None:
    call = Call(tmp_path, answered)
    assert call.refused(before_send=call.cancel.cancel) == "CANCELLED"
    assert call.seen == 0 and call.guard.row()["held"] == "0"


# --- what a header may leave in a receipt -----------------------------------------------------------------------------
@pytest.mark.parametrize(("remaining", "kept"), [
    ("99", "99"), (" 12 ", "12"), ("0.5", "0.5"), ("alice@example.test", None), ("token-abc123", None), ("9" * 40, None)])
def test_a_receipt_keeps_a_number_of_the_quota_and_never_the_text_of_a_header(tmp_path: Path, remaining: str,
                                                                             kept: str | None) -> None:
    call = Call(tmp_path, lambda request: httpx.Response(200, headers={"x-quota-remaining": remaining}, json=answered(request).json()))
    call.run()
    assert call.plan.gateway is not None
    status = call.plan.gateway.status()
    assert status["rate_limit"] == ({} if kept is None else {"remaining": kept})
    assert status["recent_attempts"][-1]["rate_limit"] == (None if kept is None else {"remaining": kept})
    if kept is None:
        assert remaining not in (tmp_path / "receipts" / "sim-gateway.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize(("reset", "kept"), [
    ("30", "30"), ("6m0s", "6m0s"), ("120ms", "120ms"), ("1h2m3.5s", "1h2m3.5s"), ("2026-12-27T08:00:00Z", "2026-12-27T08:00:00+00:00"),
    ("Sun, 27 Dec 2026 08:00:00 GMT", "2026-12-27T08:00:00+00:00"), ("account=alice", None), ("later", None), ("", None)])
def test_a_reset_is_kept_as_a_time_or_not_at_all(tmp_path: Path, reset: str, kept: str | None) -> None:
    call = Call(tmp_path, lambda request: httpx.Response(200, headers={"x-reset": reset}, json=answered(request).json()))
    assert call.plan.gateway is not None
    names = call.plan.gateway.contract.rate_limit_headers.model_copy(update={"reset": "x-reset"})
    call.plan.gateway.contract = call.plan.gateway.contract.model_copy(update={"rate_limit_headers": names})
    call.run()
    assert call.plan.gateway.last_rate_limit == ({} if kept is None else {"reset": kept})


def test_the_reason_for_the_end_is_a_word_and_no_other_text(tmp_path: Path) -> None:
    def ended(reason: str) -> Reply:
        return lambda request: httpx.Response(200, json={**answered(request).json(), "stop": reason})

    call = Call(tmp_path, ended("end_turn"), ended("alice@example.test 0912"))
    assert call.plan.gateway is not None
    from pados.compute_node.manifest import NodeCapability

    found = [call.plan.gateway.run(NodeCapability.LOCAL_INFERENCE, "sim-small", {"messages": QUESTION}, max_output_tokens=8,
                                   timeout_seconds=2, classification=DataClassification.INTERNAL).runtime.get("done_reason")
             for _ in range(2)]
    assert found == ["end_turn", None]


# --- whatever goes wrong after the text left --------------------------------------------------------------------------
def told(**usage: Any) -> Reply:
    return lambda request: httpx.Response(200, json={"served_model": "sim-small", "result": {"text": "Because."}, "stop": "end",
                                                     "usage": usage})


@pytest.mark.parametrize("usage", [{"in": -100, "out": -100}, {"in": 2, "out": -1}, {"in": 2.5, "out": 1}, {"in": True, "out": 1},
                                   {"in": "2", "out": 1}, {"in": 10 ** 40, "out": 1}, {}])
def test_a_count_that_cannot_be_true_leaves_the_most_it_can_have_cost(tmp_path: Path, usage: dict[str, Any]) -> None:
    call = Call(tmp_path, told(**usage))
    assert call.run() == "Because."
    row = call.guard.row()
    assert (row["measured"], row["unknown"], row["held"]) == ("0", format(most(1), "f"), "0")


def nested(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"[" * 200_000 + b"]" * 200_000)


def test_an_answer_that_no_reader_can_read_stays_counted(tmp_path: Path) -> None:
    call = Call(tmp_path, nested)
    assert call.refused() == "GATEWAY_RESPONSE_INVALID"
    assert (call.seen, call.guard.row()["unknown"]) == (1, format(most(1), "f"))


def _full_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: Any) -> None:
        raise OSError(28, "no space left")

    monkeypatch.setattr(AttemptRecorder, "record", full)


@pytest.mark.parametrize("reply", [answered, lost])
def test_a_receipt_that_cannot_be_written_does_not_give_the_money_back(tmp_path: Path, reply: Reply,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    call = Call(tmp_path, reply)
    _full_disk(monkeypatch)
    with pytest.raises(OSError, match="no space left"):
        call.run()
    assert (call.seen, call.guard.row()["unknown"]) == (1, format(most(1), "f"))


def test_a_receipt_that_cannot_be_written_before_anything_left_costs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV)  # refused before the request is made
    call = Call(tmp_path, answered)
    _full_disk(monkeypatch)
    with pytest.raises(OSError, match="no space left"):
        call.run()
    assert (call.seen, call.guard.row()["unknown"], call.guard.row()["held"]) == (0, "0", "0")


class Endless(httpx.SyncByteStream):
    def __init__(self, block: bytes) -> None:
        self.block, self.given = block, 0

    def __iter__(self) -> Iterator[bytes]:
        while self.given < 400:
            self.given += 1
            yield self.block


@pytest.mark.parametrize("packed", [False, True])
def test_an_answer_is_read_only_up_to_its_limit(tmp_path: Path, packed: bool) -> None:
    packer = zlib.compressobj(wbits=31)
    body = Endless(packer.compress(b"0" * 60_000_000) + packer.flush() if packed else b"0" * 65_536)
    call = Call(tmp_path, lambda _: httpx.Response(200, headers={"content-encoding": "gzip"} if packed else {}, stream=body))
    assert call.refused() == "GATEWAY_RESPONSE_INVALID"
    assert body.given <= (1 if packed else MAX_RESPONSE_BYTES // 65_536 + 1)
    assert call.guard.row()["unknown"] == format(most(1), "f")


@pytest.mark.parametrize("encoding", ["gzip, gzip", "br", "zstd"])
def test_an_answer_that_is_packed_twice_or_in_another_way_is_not_unpacked(tmp_path: Path, encoding: str) -> None:
    body = Endless(b"0" * 1024)
    call = Call(tmp_path, lambda _: httpx.Response(200, headers={"content-encoding": encoding}, stream=body))
    assert call.refused() == "GATEWAY_RESPONSE_INVALID" and body.given == 0


@pytest.mark.parametrize(("reason", "kept"), [
    ("stop", "stop"), ("STOP", "stop"), ("MAX_TOKENS", "max_tokens"), ("end_turn", "end_turn"), ("tool_calls", "tool_calls"),
    ("CustomerAlicePrivate", None), ("AliceSmith", None), ("Customer-Private", None), ("", None)])
def test_only_a_known_reason_for_the_end_is_kept(reason: str, kept: str | None) -> None:
    assert finish_word(reason) == kept
