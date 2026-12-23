# SPDX-License-Identifier: AGPL-3.0-only
"""What each model call used and, only with a price the owner entered, what it cost.

Every number names its basis: MEASURED (the runtime reported it, or PADOS timed it), ESTIMATED (computed from text) or
UNKNOWN (then there is no number). A cost is as good as the token counts it is made of, and without a price it is
UNKNOWN, never zero. A worker call links to its job, whose evidence stays the receipt; nothing is copied from it.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.logging_config import get_logger

_LOG = get_logger("pados.runtime_plane.usage")
MEASURED, ESTIMATED, UNKNOWN = "MEASURED", "ESTIMATED", "UNKNOWN"
MILLION = Decimal(1_000_000)
MAX_ROWS = 200


@dataclass(frozen=True)
class Quantity:
    value: int | None = None
    basis: str = UNKNOWN

    @classmethod
    def of(cls, measured: int | None, estimate: int | None = None) -> Quantity:
        if measured is not None:
            return cls(measured, MEASURED)
        return cls(estimate, ESTIMATED) if estimate is not None else cls()


@dataclass(frozen=True)
class UsageRecord:
    provider_id: str
    provider_kind: str
    model_name: str
    model_ref: str | None
    project_id: str | None
    purpose: str
    outcome: str
    error_code: str | None = None
    tokens_in: Quantity = Quantity()
    tokens_out: Quantity = Quantity()
    duration: Quantity = Quantity()
    chat_message_id: str | None = None
    worker_job_id: str | None = None


def set_price(session: Session, *, provider_id: str, model_name: str, currency: str, input_per_million: Decimal,
              output_per_million: Decimal) -> dict[str, Any]:
    """Enter the owner's price. It applies to later calls; costs already recorded keep the price they were made with."""
    key = {"p": provider_id, "m": model_name}
    session.execute(text("UPDATE model_prices SET replaced_at = now() WHERE provider_id = :p AND model_name = :m "
                         "AND replaced_at IS NULL"), key)
    row = session.execute(text(
        "INSERT INTO model_prices(provider_id, model_name, currency, input_per_million, output_per_million) "
        "VALUES (:p, :m, :c, :i, :o) RETURNING *"),
        {**key, "c": currency, "i": input_per_million, "o": output_per_million}).mappings().one()
    return dict(row)


def remove_price(session: Session, *, provider_id: str, model_name: str) -> bool:
    done = session.execute(text(
        "UPDATE model_prices SET replaced_at = now() WHERE provider_id = :p AND model_name = :m "
        "AND replaced_at IS NULL RETURNING id"), {"p": provider_id, "m": model_name}).first()
    return done is not None


def prices(session: Session) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(
        "SELECT id::text, provider_id, model_name, currency, input_per_million, output_per_million, entered_at "
        "FROM model_prices WHERE replaced_at IS NULL ORDER BY provider_id, model_name")).mappings()]


def _cost(session: Session, record: UsageRecord) -> dict[str, Any]:
    nothing = {"price_id": None, "cost": None, "currency": None, "cost_basis": UNKNOWN}
    if record.tokens_in.value is None or record.tokens_out.value is None:
        return nothing
    price = session.execute(text(
        "SELECT id::text, currency, input_per_million, output_per_million FROM model_prices "
        "WHERE provider_id = :p AND model_name = :m AND replaced_at IS NULL"),
        {"p": record.provider_id, "m": record.model_name}).mappings().first()
    if price is None:
        return nothing
    cost = (record.tokens_in.value * price["input_per_million"]
            + record.tokens_out.value * price["output_per_million"]) / MILLION
    both = {record.tokens_in.basis, record.tokens_out.basis} == {MEASURED}
    return {"price_id": price["id"], "cost": cost, "currency": price["currency"],
            "cost_basis": MEASURED if both else ESTIMATED}


def record_usage(session: Session, record: UsageRecord) -> str:
    return str(session.execute(text(
        """
        INSERT INTO model_usage(provider_id, provider_kind, model_name, model_ref, project_id, purpose, outcome,
          error_code, input_tokens, input_basis, output_tokens, output_basis, duration_ms, duration_basis, price_id,
          cost, currency, cost_basis, chat_message_id, worker_job_id)
        VALUES (:provider_id, :provider_kind, :model_name, :model_ref, CAST(:project_id AS uuid), :purpose, :outcome,
          :error_code, :input, :input_basis, :output, :output_basis, :duration, :duration_basis,
          CAST(:price_id AS uuid), :cost, :currency, :cost_basis, CAST(:chat_message_id AS uuid),
          CAST(:worker_job_id AS uuid))
        ON CONFLICT (worker_job_id) WHERE worker_job_id IS NOT NULL DO NOTHING
        RETURNING id::text
        """),
        {"provider_id": record.provider_id, "provider_kind": record.provider_kind, "model_name": record.model_name[:200],
         "model_ref": record.model_ref, "project_id": record.project_id, "purpose": record.purpose,
         "outcome": record.outcome, "error_code": (record.error_code or "")[:120] or None,
         "input": record.tokens_in.value, "input_basis": record.tokens_in.basis, "output": record.tokens_out.value,
         "output_basis": record.tokens_out.basis, "duration": record.duration.value,
         "duration_basis": record.duration.basis, "chat_message_id": record.chat_message_id,
         "worker_job_id": record.worker_job_id, **_cost(session, record)}).scalar_one_or_none() or "")


def _count(runtime: Mapping[str, Any], name: str, divide: int = 1) -> Quantity:
    value = runtime.get(name)
    return Quantity.of(value // divide if isinstance(value, int) and not isinstance(value, bool) else None)


def record_measured_call(session: Session, evidence: Mapping[str, Any] | None, *, project_id: str | None, purpose: str,
                         outcome: str, error_code: str | None = None, worker_job_id: str | None = None) -> None:
    """Record a worker or graph call from its measured-execution evidence. A failure here never fails the call."""
    if not evidence or not evidence.get("model_ref") or not evidence.get("provider_id"):
        return
    runtime = evidence.get("runtime") or {}
    ref = str(evidence["model_ref"])
    record = UsageRecord(str(evidence["provider_id"]), ref.split("/", 1)[0], str(evidence.get("runtime_ref") or ref), ref,
                         project_id, purpose, outcome, error_code, _count(runtime, "prompt_eval_count"),
                         _count(runtime, "eval_count"), _count(runtime, "total_duration", 1_000_000),
                         worker_job_id=worker_job_id)
    try:
        with session.begin_nested():
            record_usage(session, record)
    except SQLAlchemyError as exc:
        _LOG.warning("usage.not_recorded", purpose=purpose, error=type(exc).__name__)


_SUMMARY = """
SELECT {columns}, count(*) AS calls,
  count(*) FILTER (WHERE outcome = 'SUCCEEDED') AS succeeded,
  sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, sum(duration_ms) AS duration_ms,
  count(*) FILTER (WHERE input_basis = 'ESTIMATED' OR output_basis = 'ESTIMATED') AS estimated_calls,
  count(*) FILTER (WHERE input_basis = 'UNKNOWN' OR output_basis = 'UNKNOWN') AS unknown_calls,
  count(*) FILTER (WHERE cost_basis = 'UNKNOWN') AS unpriced_calls
FROM model_usage u {join}
WHERE recorded_at >= now() - make_interval(days => :days)
  AND (CAST(:project AS uuid) IS NULL OR u.project_id = CAST(:project AS uuid))
GROUP BY {columns} ORDER BY calls DESC LIMIT :limit
"""
_COSTS = """
SELECT {columns}, currency, sum(cost) AS cost, bool_or(cost_basis = 'ESTIMATED') AS estimated
FROM model_usage u {join}
WHERE cost IS NOT NULL AND recorded_at >= now() - make_interval(days => :days)
  AND (CAST(:project AS uuid) IS NULL OR u.project_id = CAST(:project AS uuid))
GROUP BY {columns}, currency ORDER BY currency
"""
_GROUPS = {"model": (("provider_id", "model_name"), ""),
           "project": (("project_id", "p.name"), "LEFT JOIN projects p ON p.id = u.project_id")}


def _basis(row: RowMapping) -> str:
    """A total is only as good as its weakest part."""
    return UNKNOWN if row["unknown_calls"] else ESTIMATED if row["estimated_calls"] else MEASURED


def summary(session: Session, *, group: str, days: int, project_id: str | None = None) -> list[dict[str, Any]]:
    """Totals per model or per project. Different currencies are never added together."""
    columns, join = _GROUPS[group]
    listed = ", ".join(columns)
    values = {"days": days, "project": project_id, "limit": MAX_ROWS}
    names = [column.split(".")[-1] for column in columns]

    def key(row: RowMapping) -> tuple[str, ...]:
        return tuple(str(row[name]) for name in names)

    costs: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in session.execute(text(_COSTS.format(columns=listed, join=join)), values).mappings():
        costs.setdefault(key(row), []).append({"currency": row["currency"], "cost": str(row["cost"]),
                                               "basis": ESTIMATED if row["estimated"] else MEASURED})
    rows = session.execute(text(_SUMMARY.format(columns=listed, join=join)), values).mappings()
    return [{**{name: None if row[name] is None else str(row[name]) for name in names},
             **{name: None if row[name] is None else int(row[name]) for name in (
                 "calls", "succeeded", "input_tokens", "output_tokens", "duration_ms", "unknown_calls",
                 "estimated_calls", "unpriced_calls")},
             "tokens_basis": _basis(row), "costs": costs.get(key(row), [])} for row in rows]


def recent(session: Session, *, limit: int = 50, project_id: str | None = None) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(
        """
        SELECT id::text, recorded_at, provider_id, provider_kind, model_name, project_id::text, purpose, outcome,
          error_code, input_tokens, input_basis, output_tokens, output_basis, duration_ms, duration_basis,
          cost::text, currency, cost_basis, chat_message_id::text, worker_job_id::text
        FROM model_usage WHERE CAST(:project AS uuid) IS NULL OR project_id = CAST(:project AS uuid)
        ORDER BY recorded_at DESC LIMIT :limit
        """), {"project": project_id, "limit": min(limit, MAX_ROWS)}).mappings()]
