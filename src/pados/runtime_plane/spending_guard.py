# SPDX-License-Identifier: AGPL-3.0-only
"""The spending check around one gateway call: the owner's price, the most each attempt can cost, and what it did cost.

The most an attempt can cost needs no tokenizer: a token is at least one byte of the text, and the answer has a fixed
limit. So the input is counted as its UTF-8 bytes plus a margin for the message frame, which is far more than it will
be. Without a price of the owner there is no number, and with a limit such a call is refused, never guessed. A picture
has no such proof; it is counted with a fixed high number (``pados.pictures.cost``).
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.compute_node.backends import BackendOutput
from pados.compute_node.gateway import GatewayBackend
from pados.compute_node.manifest import NodeCapability
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.logging_config import get_logger
from pados.pictures.contract import Picture
from pados.pictures.cost import most_picture_tokens
from pados.runtime_plane.spending import (
    COST_UNKNOWN,
    CURRENCY_MISMATCH,
    LIMIT_REACHED,
    Hold,
    Limit,
    SpendingLedger,
    SpendingRefused,
    Spent,
)
from pados.runtime_plane.usage import ESTIMATED, MEASURED, MILLION, UNKNOWN

_LOG = get_logger("pados.runtime_plane.spending")
FRAME_TOKENS = 32  # per message, for role names and separators
PRICE_UNREADABLE = "SPENDING_PRICE_UNREADABLE"
COST_CHANGED = "CLOUD_OFFER_CHANGED"  # the same words as for an offer that changed before it was approved
SessionFactory = Callable[[], AbstractContextManager[Session]]


@dataclass(frozen=True)
class Rate:
    currency: str
    input_per_million: Decimal
    output_per_million: Decimal

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        return (tokens_in * self.input_per_million + tokens_out * self.output_per_million) / MILLION


@dataclass(frozen=True)
class ApprovedCost:
    """The most a person agreed to pay for one call. ``most`` is None when the offer said that the cost is unknown."""

    most: Decimal | None
    currency: str | None

    def covers(self, rate: Rate | None, most: Decimal | None) -> bool:
        if rate is None or most is None or self.most is None:
            return rate is None and self.most is None
        return rate.currency == self.currency and most <= self.most


def most_input_tokens(messages: Sequence[Mapping[str, str]], pictures: Sequence[Picture] = ()) -> int:
    return sum(len(item["content"].encode("utf-8")) + FRAME_TOKENS for item in messages) + most_picture_tokens(pictures)


def record_audit(session: Session, *, entity: str, name: str, event: str, actor: str, before: Mapping[str, Any] | None = None,
                 after: Mapping[str, Any] | None = None) -> None:
    """One row in the existing audit table. ``name`` is a provider or message id, never text of a person."""
    session.execute(text(
        "INSERT INTO audit_events (entity_type, entity_id, event_type, actor, before_state, after_state) VALUES "
        "(:entity, CAST(:id AS uuid), :event, :actor, CAST(:before AS jsonb), CAST(:after AS jsonb))"),
        {"entity": entity, "id": str(uuid5(NAMESPACE_URL, f"pados:{entity}:{name}")), "event": event, "actor": actor,
         "before": json.dumps(dict(before or {}), sort_keys=True), "after": json.dumps(dict(after or {}), sort_keys=True)})


@dataclass
class Charge:
    """The holds of one call: one for each attempt, because each attempt may be charged."""

    ledger: SpendingLedger
    provider_id: str
    rate: Rate | None
    most: Decimal | None
    refused: Callable[[str], None]
    _open: Hold | None = None  # the attempt that is running
    _sent: list[Hold] = field(default_factory=list)

    def before_attempt(self) -> None:
        """Runs before each attempt; raises ``SpendingRefused`` instead of letting it be sent."""
        self._drop_unsent()
        try:
            self._open = self.ledger.hold(self.provider_id, self.rate.currency if self.rate else None, self.most)
        except SpendingRefused as exc:
            self.finished_without_answer()
            self.refused(exc.code)
            raise

    def _end(self, change: Callable[[], None]) -> None:
        """Bookkeeping after the fact never costs the reader an answer. What fails here stays held, at its maximum."""
        try:
            change()
        except SpendingRefused as exc:
            _LOG.warning("spending.not_settled", provider_id=self.provider_id, error=exc.code)

    def _drop_unsent(self) -> None:
        if (hold := self._open) is not None:
            self._open = None
            self._end(lambda: self.ledger.release(hold))

    def sent(self) -> None:
        if self._open is not None:
            self._sent.append(self._open)
            self._open = None

    def check_agreed(self, approved: ApprovedCost) -> None:
        """Raises ``SpendingRefused`` when an attempt could cost more than a person agreed to."""
        if not approved.covers(self.rate, self.most):
            self.refused(COST_CHANGED)
            raise SpendingRefused(COST_CHANGED)

    def answered(self, tokens_in: int | None, tokens_out: int | None) -> None:
        """The last attempt answered. Earlier ones may have been charged as well, and nobody knows."""
        self._drop_unsent()
        if self._sent and self.rate is not None and tokens_in is not None and tokens_out is not None:
            last, cost = self._sent.pop(), self.rate.cost(tokens_in, tokens_out)
            self._end(lambda: self.ledger.settle(last, MEASURED, cost))
        self.finished_without_answer()

    def refused_by_gateway(self) -> None:
        """The gateway answered the attempt that was just sent with a refusal, so it did no work for it. What earlier
        attempts cost stays as unknown as it was."""
        if self._sent:
            last = self._sent.pop()
            self._end(lambda: self.ledger.release(last))

    def finished_without_answer(self) -> None:
        self._drop_unsent()
        while self._sent:
            self._unknown(self._sent.pop())

    def _unknown(self, hold: Hold) -> None:
        self._end(lambda: self.ledger.settle(hold, UNKNOWN, hold.amount))


class SpendingGuard:
    def __init__(self, settings: Settings, sessions: SessionFactory, *, ledger: SpendingLedger | None = None) -> None:
        self.sessions = sessions
        self.ledger = ledger or SpendingLedger(Path(settings.providers_setup_path).resolve().parent / "spending.json")

    def rate(self, provider_id: str, model: str) -> Rate | None:
        with self.sessions() as session:
            row = session.execute(text(
                "SELECT currency, input_per_million, output_per_million FROM model_prices WHERE provider_id = :p "
                "AND model_name = :m AND replaced_at IS NULL"), {"p": provider_id, "m": model}).mappings().first()
        return None if row is None else Rate(row["currency"], row["input_per_million"], row["output_per_million"])

    def _take_over(self, provider_id: str) -> None:
        if provider_id in self.ledger.read().seen:
            return
        month = self.ledger.month()
        with self.sessions() as session:
            rows = session.execute(text(
                "SELECT currency, coalesce(sum(cost) FILTER (WHERE cost_basis = 'MEASURED'), 0) AS measured, "
                "coalesce(sum(cost) FILTER (WHERE cost_basis <> 'MEASURED'), 0) AS estimated FROM model_usage "
                "WHERE provider_id = :p AND cost IS NOT NULL "
                "AND to_char(recorded_at AT TIME ZONE 'UTC', 'YYYY-MM') = :month GROUP BY currency"),
                {"p": provider_id, "month": month}).mappings().all()
        self.ledger.take_over(provider_id, tuple(
            Spent(provider_id, month, row["currency"], Decimal(row["measured"]), Decimal(row["estimated"])) for row in rows))

    def charge(self, provider_id: str, model: str, messages: Sequence[Mapping[str, str]], max_output: int,
               pictures: Sequence[Picture] = ()) -> Charge:
        """Raises ``SpendingRefused`` when there is a limit and the price can not be read. Without a limit the cost of
        such a call is unknown, as its usage record says."""
        rate = self._price(provider_id, model, needed=False)
        most = None if rate is None else rate.cost(most_input_tokens(messages, pictures), max_output)
        return Charge(self.ledger, provider_id, rate, most, lambda code: self._audit_refusal(provider_id, model, code, most))

    def _price(self, provider_id: str, model: str, *, needed: bool) -> Rate | None:
        rate = None
        try:
            rate = self.rate(provider_id, model)
            self._take_over(provider_id)
        except SQLAlchemyError:
            if needed or provider_id in self.ledger.read().limits:
                raise SpendingRefused(PRICE_UNREADABLE) from None
        return rate

    def run(self, gateway: GatewayBackend, provider_id: str, model: str, messages: Sequence[Mapping[str, str]], *,
            max_output: int, classification: DataClassification, idempotency_key: str | None = None,
            on_sent: Callable[[], None] = lambda: None, before_send: Callable[[], None] = lambda: None,
            pictures: Sequence[Picture] = (), pause: Callable[[float], None] | None = None,
            approved: ApprovedCost | None = None) -> BackendOutput:
        """The gateway call inside its limit. Every attempt is held before it leaves and settled afterwards. With
        ``approved``, the price is read again before each attempt, and one that rose since stops the call."""
        charge = self.charge(provider_id, model, messages, max_output, pictures)
        tokens = most_input_tokens(messages, pictures)

        def permitted() -> None:
            before_send()
            if approved is not None:
                charge.rate = self._price(provider_id, model, needed=True)
                charge.most = None if charge.rate is None else charge.rate.cost(tokens, max_output)
                charge.check_agreed(approved)
            charge.before_attempt()

        def sent() -> None:
            charge.sent()
            on_sent()

        usage: dict[str, int] = {}
        try:
            output = gateway.run(NodeCapability.LOCAL_INFERENCE, model, {"messages": list(messages), "pictures": tuple(pictures)},
                                 max_output_tokens=max_output, timeout_seconds=gateway.contract.timeouts.read_seconds,
                                 classification=classification, idempotency_key=idempotency_key, on_sent=sent,
                                 before_send=permitted, on_refused=charge.refused_by_gateway, pause=pause)
            usage = output.runtime.get("usage") or {}
            return output
        finally:
            charge.answered(usage.get("prompt_tokens"), usage.get("completion_tokens"))

    def _audit_refusal(self, provider_id: str, model: str, code: str, most: Decimal | None) -> None:
        try:
            with self.sessions() as session:
                record_audit(session, entity="provider_spending", name=provider_id, event="SPENDING_REFUSED", actor="pados",
                             after={"provider_id": provider_id, "model": model, "code": code,
                                    "most": None if most is None else format(most, "f")})
        except SQLAlchemyError as exc:  # the call stays refused
            _LOG.warning("spending.refusal_not_audited", provider_id=provider_id, error=type(exc).__name__)

    def outlook(self, provider_id: str, model: str, messages: Sequence[Mapping[str, str]], likely_in: int,
                max_output: int, pictures: Sequence[Picture] = ()) -> dict[str, Any]:
        """What a call would cost and whether the limit allows it, without holding anything."""
        try:
            rate = self.rate(provider_id, model)
            self._take_over(provider_id)
        except SQLAlchemyError:
            raise SpendingRefused(PRICE_UNREADABLE) from None
        book, month = self.ledger.read(), self.ledger.month()
        limit = book.limits.get(provider_id)
        shown = {"limit": None if limit is None else format(limit.amount, "f"),
                 "limit_currency": None if limit is None else limit.currency, "month": month}
        if rate is None:
            return {**shown, "basis": UNKNOWN, "currency": None, "likely": None, "most": None, "used": None,
                    "refusal": COST_UNKNOWN if limit is not None else None}
        most, used = rate.cost(most_input_tokens(messages, pictures), max_output), book.used(provider_id, month, rate.currency)
        refusal = None
        if limit is not None:
            refusal = CURRENCY_MISMATCH if limit.currency != rate.currency else \
                LIMIT_REACHED if used + most > limit.amount else None
        return {**shown, "basis": ESTIMATED, "currency": rate.currency, "likely": format(rate.cost(likely_in, max_output), "f"),
                "most": format(most, "f"), "used": format(used, "f"), "refusal": refusal}

    def set_limit(self, provider_id: str, limit: Limit, *, actor: str) -> None:
        with self.sessions() as session:
            self._take_over(provider_id)
            before = self.ledger.read().limits.get(provider_id)
            record_audit(session, entity="provider_spending", name=provider_id, event="SPENDING_LIMIT_SET", actor=actor,
                         before=_shown(before), after={"provider_id": provider_id, **_shown(limit)})
            session.flush()
            self.ledger.set_limit(provider_id, limit)

    def remove_limit(self, provider_id: str, *, actor: str) -> bool:
        with self.sessions() as session:
            before = self.ledger.read().limits.get(provider_id)
            if before is None:
                return False
            record_audit(session, entity="provider_spending", name=provider_id, event="SPENDING_LIMIT_REMOVED",
                         actor=actor, before=_shown(before), after={"provider_id": provider_id})
            session.flush()
            return self.ledger.remove_limit(provider_id)


def _shown(limit: Limit | None) -> dict[str, str]:
    return {} if limit is None else {"currency": limit.currency, "amount": format(limit.amount, "f")}
