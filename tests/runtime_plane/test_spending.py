# SPDX-License-Identifier: AGPL-3.0-only
"""The monthly limit: checked before each attempt, atomic between processes, and conservative about unknown costs."""
from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest

from pados.runtime_plane.spending import Limit, SpendingLedger, SpendingRefused, Spent, view
from pados.runtime_plane.spending_guard import Charge, Rate, most_input_tokens

RATE = Rate("USD", D(1_000_000), D(1_000_000))  # one unit of money per token, to keep the sums readable


def ledger(folder: Path, day: datetime | None = None) -> SpendingLedger:
    return SpendingLedger(folder / "spending.json", clock=lambda: day or datetime(2026, 12, 24, tzinfo=UTC))


def charge(book: SpendingLedger, most: int = 10, *, rate: Rate | None = RATE,
           refused: Callable[[str], None] = lambda _: None) -> Charge:
    return Charge(book, "gw", rate, D(most) if rate else None, refused)


def row(book: SpendingLedger) -> dict[str, object]:
    return next(item for item in view(book.read(), book.month()) if item["provider_id"] == "gw")


def test_an_answer_replaces_the_hold_by_what_it_cost(tmp_path: Path) -> None:
    book = ledger(tmp_path)
    book.set_limit("gw", Limit("USD", D(15)))
    call = charge(book)
    call.before_attempt()
    assert (row(book)["held"], row(book)["used"]) == ("10", "10")
    with pytest.raises(SpendingRefused, match="^SPENDING_LIMIT_REACHED$"):
        charge(book).before_attempt()  # at the same time only 5 are left
    call.sent()
    call.answered(2, 1)
    assert (row(book)["measured"], row(book)["held"], row(book)["left"]) == ("3", "0", "12")
    charge(book).before_attempt()


def test_an_unknown_cost_stays_at_the_most_it_can_be(tmp_path: Path) -> None:
    book = ledger(tmp_path)
    book.set_limit("gw", Limit("USD", D(100)))
    call = charge(book)
    call.before_attempt()
    call.sent()
    call.before_attempt()  # a retry: the first attempt may have been charged as well
    call.sent()
    call.answered(2, 1)
    assert (row(book)["measured"], row(book)["unknown"]) == ("3", "10")
    silent = charge(book)
    silent.before_attempt()
    silent.sent()
    silent.answered(None, 4)  # the gateway told no count
    assert row(book)["unknown"] == "20"


def test_nothing_is_counted_for_an_attempt_that_never_left_or_was_refused(tmp_path: Path) -> None:
    book = ledger(tmp_path)
    for end in ("unsent", "refused"):
        call = charge(book)
        call.before_attempt()
        if end == "refused":
            call.sent()
            call.refused_by_gateway()
        call.answered(None, None)
    assert view(book.read(), book.month()) == [] or row(book)["used"] == "0"


def test_a_limit_without_a_price_refuses_and_says_so_once(tmp_path: Path) -> None:
    book, seen = ledger(tmp_path), []  # type: ignore[var-annotated]
    charge(book, rate=None).before_attempt()  # no limit: allowed, and shown as unpriced elsewhere
    book.set_limit("gw", Limit("USD", D(5)))
    with pytest.raises(SpendingRefused, match="^SPENDING_COST_UNKNOWN$"):
        charge(book, rate=None, refused=seen.append).before_attempt()
    with pytest.raises(SpendingRefused, match="^SPENDING_CURRENCY_MISMATCH$"):
        charge(book, rate=Rate("TWD", D(1), D(1)), refused=seen.append).before_attempt()
    assert seen == ["SPENDING_COST_UNKNOWN", "SPENDING_CURRENCY_MISMATCH"]


def test_a_new_month_starts_at_zero_and_a_late_answer_counts_where_it_began(tmp_path: Path) -> None:
    december, january = ledger(tmp_path), ledger(tmp_path, datetime(2027, 1, 1, tzinfo=UTC))
    december.set_limit("gw", Limit("USD", D(10)))
    call = charge(december)
    call.before_attempt()
    charge(january).before_attempt()
    call.sent()
    call.answered(1, 1)
    assert row(december)["measured"] == "2" and row(january)["measured"] == "0"


def test_calls_from_before_are_taken_over_once(tmp_path: Path) -> None:
    book = ledger(tmp_path)
    earlier = (Spent("gw", "2026-12", "USD", D(4), D(1)),)
    book.take_over("gw", earlier)
    book.take_over("gw", earlier)
    assert (row(book)["measured"], row(book)["estimated"], row(book)["used"]) == ("4", "1", "5")


def test_settling_twice_counts_once_and_removing_a_limit_keeps_the_amounts(tmp_path: Path) -> None:
    book = ledger(tmp_path)
    hold = book.hold("gw", "USD", D(10))
    assert hold is not None
    book.settle(hold, "MEASURED", D(3))
    book.settle(hold, "MEASURED", D(3))
    book.set_limit("gw", Limit("USD", D(5)))
    assert book.remove_limit("gw") is True and book.remove_limit("gw") is False
    assert row(book)["used"] == "3" and row(book)["limit"] is None


@pytest.mark.parametrize("damage", ["{", '{"schema": "other"}',
                                    '{"schema":"pados.spending.v1","limits":{"gw":{"currency":"USD","amount":"-1"}},'
                                    '"spent":[],"holds":[],"seen":[]}'])
def test_a_damaged_file_refuses_instead_of_forgetting_the_limit(tmp_path: Path, damage: str) -> None:
    (tmp_path / "spending.json").write_text(damage, encoding="utf-8")
    with pytest.raises(SpendingRefused, match="^SPENDING_STORE_UNREADABLE$"):
        charge(ledger(tmp_path)).before_attempt()


def test_processes_at_the_same_time_can_not_pass_the_limit_together(tmp_path: Path) -> None:
    book = SpendingLedger(tmp_path / "spending.json")
    book.set_limit("gw", Limit("USD", D(35)))
    code = ("import sys; from decimal import Decimal; from pathlib import Path\n"
            "from pados.runtime_plane.spending import SpendingLedger, SpendingRefused\n"
            "made = 0\n"
            "for _ in range(4):\n"
            "    try:\n        made += SpendingLedger(Path(sys.argv[1])).hold('gw', 'USD', Decimal(10)) is not None\n"
            "    except SpendingRefused:\n        pass\n"
            "raise SystemExit(made)\n")
    running = [subprocess.Popen([sys.executable, "-c", code, str(book.path)]) for _ in range(3)]
    assert sum(item.wait(60) for item in running) == 3
    assert book.read().used("gw", book.month(), "USD") == D(30)


def test_the_most_a_text_can_be_covers_every_tokenizer() -> None:
    assert most_input_tokens([{"role": "user", "content": "\u5e6b\u6d66"}]) >= 6


def test_the_file_takes_no_amount_below_zero(tmp_path: Path) -> None:
    book = ledger(tmp_path)
    hold = book.hold("gw", "USD", D(10))
    assert hold is not None
    for wrong in (D(-1), D("NaN"), D("Infinity")):
        with pytest.raises(SpendingRefused, match="^SPENDING_AMOUNT_INVALID$"):
            book.settle(hold, "MEASURED", wrong)
        with pytest.raises(SpendingRefused, match="^SPENDING_AMOUNT_INVALID$"):
            book.hold("gw", "USD", wrong)
        with pytest.raises(SpendingRefused, match="^SPENDING_AMOUNT_INVALID$"):
            book.set_limit("gw", Limit("USD", wrong))
        with pytest.raises(SpendingRefused, match="^SPENDING_AMOUNT_INVALID$"):
            book.take_over("new", (Spent("new", "2026-12", "USD", wrong),))
    assert (row(book)["used"], row(book)["held"], row(book)["measured"]) == ("10", "10", "0")


def _written(folder: Path, *spent: dict[str, str]) -> SpendingLedger:
    (folder / "spending.json").write_text(json.dumps({
        "schema": "pados.spending.v1", "limits": {"gw": {"currency": "USD", "amount": "50"}}, "holds": [],
        "seen": ["gw", "other"], "spent": [{"month": "2026-12", "currency": "USD", "estimated": "0", "unknown": "0", **item}
                                            for item in spent]}), encoding="utf-8")
    return ledger(folder)


def test_a_file_that_is_already_below_zero_is_counted_again_and_locks_nobody_out(tmp_path: Path) -> None:
    book = _written(tmp_path, {"provider_id": "gw", "measured": "-7", "unknown": "5"}, {"provider_id": "other", "measured": "4"},
                    {"provider_id": "gw", "measured": "9", "month": "2026-11"})
    found = book.read()
    assert found.used("other", "2026-12", "USD") == D(4) and found.used("gw", "2026-11", "USD") == D(9)
    assert found.seen == ("other",)  # the usage records of this month are counted again for this one
    book.take_over("gw", (Spent("gw", "2026-12", "USD", D(6)),))
    assert (row(book)["measured"], row(book)["unknown"], row(book)["left"]) == ("6", "5", "39")
    assert book.read().seen == ("other", "gw")


def test_a_wrong_sum_of_an_earlier_month_does_not_count_this_month_twice(tmp_path: Path) -> None:
    book = _written(tmp_path, {"provider_id": "gw", "measured": "-7", "month": "2026-11"}, {"provider_id": "gw", "measured": "4"})
    found = book.read()
    assert found.seen == ("gw", "other") and found.used("gw", "2026-12", "USD") == D(4)
    assert found.used("gw", "2026-11", "USD") == D(0)


def test_a_limit_or_a_hold_below_zero_still_makes_the_file_unreadable(tmp_path: Path) -> None:
    _written(tmp_path)
    path = tmp_path / "spending.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"50"', '"-50"'), encoding="utf-8")
    with pytest.raises(SpendingRefused, match="^SPENDING_STORE_UNREADABLE$"):
        ledger(tmp_path).read()
