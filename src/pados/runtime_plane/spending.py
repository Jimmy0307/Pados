# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's monthly spending limit per gateway provider, and what this month already used of it.

One small JSON file beside the provider setup, changed only under the store lock, is the whole mechanism: every PADOS
process sees the same amounts, so two calls at the same time can not both take the last part of a limit.

Before each attempt the MOST it can cost is held. Afterwards the hold becomes what the call cost, MEASURED or
ESTIMATED, or, when nobody knows, stays at the maximum as UNKNOWN. A process that ends in the middle leaves its hold,
which keeps counting. No amount is below zero: a count that a gateway made up must not give money back. The months are
calendar months in UTC. Amounts in different currencies are never added.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from pados.connectivity.storage import atomic_write_json, read_json, store_lock
from pados.runtime_plane.usage import ESTIMATED, MEASURED, UNKNOWN

SCHEMA = "pados.spending.v1"
KEPT_MONTHS = 24
LIMIT_REACHED = "SPENDING_LIMIT_REACHED"
COST_UNKNOWN = "SPENDING_COST_UNKNOWN"
CURRENCY_MISMATCH = "SPENDING_CURRENCY_MISMATCH"
STORE_INVALID = "SPENDING_STORE_UNREADABLE"
AMOUNT_INVALID = "SPENDING_AMOUNT_INVALID"
BASES = (MEASURED, ESTIMATED, UNKNOWN)


class SpendingRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Limit:
    currency: str
    amount: Decimal


@dataclass(frozen=True)
class Hold:
    """The most one attempt can cost, taken before it is sent."""

    hold_id: str
    provider_id: str
    month: str
    currency: str
    amount: Decimal


@dataclass(frozen=True)
class Spent:
    """What one provider used in one month and one currency."""

    provider_id: str
    month: str
    currency: str
    measured: Decimal = Decimal(0)
    estimated: Decimal = Decimal(0)
    unknown: Decimal = Decimal(0)  # calls whose cost nobody knows, counted at the most they can have cost

    @property
    def total(self) -> Decimal:
        return self.measured + self.estimated + self.unknown

    @property
    def below_zero(self) -> bool:
        return min(self.measured, self.estimated, self.unknown) < 0

    def plus(self, basis: str, amount: Decimal) -> Spent:
        name = {MEASURED: "measured", ESTIMATED: "estimated", UNKNOWN: "unknown"}[basis]
        return replace(self, **{name: getattr(self, name) + amount})


@dataclass(frozen=True)
class Book:
    limits: Mapping[str, Limit] = field(default_factory=dict)
    spent: tuple[Spent, ...] = ()
    holds: tuple[Hold, ...] = ()
    seen: tuple[str, ...] = ()  # providers whose earlier calls of the first month were already taken over

    def used(self, provider_id: str, month: str, currency: str) -> Decimal:
        return (sum((s.total for s in self.spent if (s.provider_id, s.month, s.currency) == (provider_id, month, currency)),
                    Decimal(0)) + self.held(provider_id, month, currency))

    def held(self, provider_id: str, month: str, currency: str) -> Decimal:
        return sum((h.amount for h in self.holds
                    if (h.provider_id, h.month, h.currency) == (provider_id, month, currency)), Decimal(0))

    def add(self, provider_id: str, month: str, currency: str, basis: str, amount: Decimal) -> Book:
        _checked(amount)
        key = (provider_id, month, currency)
        row = next((s for s in self.spent if (s.provider_id, s.month, s.currency) == key), Spent(*key))
        others = tuple(s for s in self.spent if (s.provider_id, s.month, s.currency) != key)
        return replace(self, spent=(*others, row.plus(basis, amount)))


    def without_wrong_sums(self, month: str) -> Book:
        """Earlier versions could write a sum below zero, from counts that a gateway made up. What was really spent is
        not known from it, but the usage records know: for this month the provider counts as not taken over, so they are
        counted again. What was held at its maximum stays. An earlier month limits nothing any more."""
        wrong = {(item.provider_id, item.month) for item in self.spent if item.below_zero}
        if not wrong:
            return self
        spent = tuple(replace(item, measured=Decimal(0), estimated=Decimal(0), unknown=max(Decimal(0), item.unknown))
                      if (item.provider_id, item.month) in wrong else item for item in self.spent)
        return replace(self, spent=spent, seen=tuple(item for item in self.seen if (item, month) not in wrong))


def _checked(amount: Decimal) -> Decimal:
    if not amount.is_finite() or amount < 0:
        raise SpendingRefused(AMOUNT_INVALID)
    return amount


def _amount(value: Any, *, signed: bool = False) -> Decimal:
    if not isinstance(value, str):
        raise ValueError
    amount = Decimal(value)
    if not amount.is_finite() or (amount < 0 and not signed):
        raise ValueError
    return amount


def _sum(value: Any) -> Decimal:
    return _amount(value, signed=True)  # ``Book.without_wrong_sums`` repairs one that is below zero


def _parse(document: Any) -> Book:
    try:
        if document["schema"] != SCHEMA:
            raise ValueError
        return Book(
            {str(key): Limit(str(item["currency"]), _amount(item["amount"])) for key, item in document["limits"].items()},
            tuple(Spent(str(i["provider_id"]), str(i["month"]), str(i["currency"]), _sum(i["measured"]),
                        _sum(i["estimated"]), _sum(i["unknown"])) for i in document["spent"]),
            tuple(Hold(str(i["hold_id"]), str(i["provider_id"]), str(i["month"]), str(i["currency"]),
                       _amount(i["amount"])) for i in document["holds"]),
            tuple(str(item) for item in document["seen"]))
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation):
        raise SpendingRefused(STORE_INVALID) from None


def _plain(item: Spent | Hold | Limit) -> dict[str, str]:
    return {key: format(value, "f") if isinstance(value, Decimal) else value for key, value in vars(item).items()}


def this_month(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m")


def _now() -> datetime:
    return datetime.now(UTC)


class SpendingLedger:
    def __init__(self, path: Path, *, clock: Callable[[], datetime] = _now) -> None:
        self.path, self._clock = path, clock

    def month(self) -> str:
        return this_month(self._clock())

    def _load(self) -> Book:
        """An unreadable file is never an empty one: that would forget a limit."""
        if not self.path.exists():
            return Book()
        try:
            return _parse(read_json(self.path)).without_wrong_sums(self.month())
        except (OSError, ValueError):
            raise SpendingRefused(STORE_INVALID) from None

    def _change(self, change: Callable[[Book], Book]) -> Book:
        try:
            return self._changed(change)
        except OSError:  # a lock that is held too long, or a full disk
            raise SpendingRefused(STORE_INVALID) from None

    def _changed(self, change: Callable[[Book], Book]) -> Book:
        with store_lock(self.path):
            book = change(self._load())
            kept = sorted({item.month for item in book.spent}, reverse=True)[:KEPT_MONTHS]
            book = replace(book, spent=tuple(item for item in book.spent if item.month in kept))
            atomic_write_json(self.path, {
                "schema": SCHEMA, "limits": {key: _plain(item) for key, item in book.limits.items()},
                "spent": [_plain(item) for item in book.spent], "holds": [_plain(item) for item in book.holds],
                "seen": list(book.seen)})
        return book

    def read(self) -> Book:
        try:
            with store_lock(self.path):
                return self._load()
        except OSError:
            raise SpendingRefused(STORE_INVALID) from None

    def set_limit(self, provider_id: str, limit: Limit) -> Book:
        _checked(limit.amount)
        return self._change(lambda book: replace(book, limits={**book.limits, provider_id: limit}))

    def remove_limit(self, provider_id: str) -> bool:
        found = False

        def drop(book: Book) -> Book:
            nonlocal found
            found = provider_id in book.limits
            return replace(book, limits={key: item for key, item in book.limits.items() if key != provider_id})

        self._change(drop)
        return found

    def take_over(self, provider_id: str, earlier: tuple[Spent, ...]) -> None:
        """Count, once per provider, what this month's calls cost before this file knew the provider."""
        def add(book: Book) -> Book:
            if provider_id in book.seen:
                return book
            for item in earlier:
                for basis, amount in ((MEASURED, item.measured), (ESTIMATED, item.estimated)):
                    book = book.add(provider_id, item.month, item.currency, basis, amount)
            return replace(book, seen=(*book.seen, provider_id))

        self._change(add)

    def hold(self, provider_id: str, currency: str | None, most: Decimal | None) -> Hold | None:
        """Take the most one attempt can cost, or refuse. None when there is no price and also no limit."""
        if most is not None:
            _checked(most)
        month = self.month()
        made: list[Hold] = []

        def take(book: Book) -> Book:
            limit = book.limits.get(provider_id)
            if currency is None or most is None:
                if limit is not None:  # an unknown cost can not be shown to stay below a limit
                    raise SpendingRefused(COST_UNKNOWN)
                return book
            if limit is not None and limit.currency != currency:
                raise SpendingRefused(CURRENCY_MISMATCH)
            if limit is not None and book.used(provider_id, month, currency) + most > limit.amount:
                raise SpendingRefused(LIMIT_REACHED)
            made.append(Hold(uuid4().hex, provider_id, month, currency, most))
            return replace(book, holds=(*book.holds, made[0]))

        self._change(take)
        return made[0] if made else None

    def release(self, hold: Hold) -> None:
        """The attempt was never sent, or the gateway refused it."""
        self._change(lambda book: replace(book, holds=tuple(h for h in book.holds if h.hold_id != hold.hold_id)))

    def settle(self, hold: Hold, basis: str, cost: Decimal) -> None:
        def turn(book: Book) -> Book:
            if all(item.hold_id != hold.hold_id for item in book.holds):
                return book  # settled already: never counted twice
            rest = replace(book, holds=tuple(h for h in book.holds if h.hold_id != hold.hold_id))
            return rest.add(hold.provider_id, hold.month, hold.currency, basis, cost)

        self._change(turn)


def view(book: Book, month: str) -> list[dict[str, Any]]:
    """This month per provider and currency, with every part of the sum and how good it is."""
    keys = {(s.provider_id, s.currency) for s in book.spent if s.month == month} \
        | {(h.provider_id, h.currency) for h in book.holds if h.month == month} \
        | {(key, item.currency) for key, item in book.limits.items()}
    rows = []
    for provider_id, currency in sorted(keys):
        row = next((s for s in book.spent if (s.provider_id, s.month, s.currency) == (provider_id, month, currency)),
                   Spent(provider_id, month, currency))
        limit, used = book.limits.get(provider_id), book.used(provider_id, month, currency)
        own = limit if limit is not None and limit.currency == currency else None
        rows.append({"provider_id": provider_id, "currency": currency, "measured": format(row.measured, "f"),
                     "estimated": format(row.estimated, "f"), "unknown": format(row.unknown, "f"),
                     "held": format(book.held(provider_id, month, currency), "f"), "used": format(used, "f"),
                     "limit": None if own is None else format(own.amount, "f"),
                     "left": None if own is None else format(max(Decimal(0), own.amount - used), "f")})
    return rows
