# SPDX-License-Identifier: AGPL-3.0-only
"""From the spool into PostgreSQL, and back out for the operator.

A server delivers in a background thread that only exists while it runs (``audit_lifespan``). A batch file is deleted
after its transaction committed; if that is interrupted the batch is delivered again and the event ids keep it from
being stored twice. The same thread finds sessions that ended by themselves, because nobody calls PADOS for those.
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from typing import Any
from uuid import UUID, uuid5

from fastapi import FastAPI
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError

from pados.config import Settings, lane_settings
from pados.identity.audit import AuditEvent, EventType, IdentityAudit, read_batch, session_ref
from pados.identity.errors import IdentityError
from pados.identity.sessions import IdentityService
from pados.identity.store import StoreState
from pados.identity.tokens import control_binding
from pados.logging_config import get_logger

DELIVERY_SECONDS = 5.0
EXPIRY_CHECK_EVERY = 12  # deliveries
_EXPIRY_NAMESPACE = UUID("5f0a3f0e-6d0c-4b53-9b53-0f9d8f0f2c23")
_COLUMNS = ("event_id", "occurred_at", "event_type", "outcome", "reason", "subject_kind", "subject_id", "provider_id",
            "session_ref", "surface", "occurrences")
_INSERT = text(f"INSERT INTO identity_audit_events ({', '.join(_COLUMNS)}) "  # noqa: S608 - fixed names
               f"VALUES ({', '.join(':' + name for name in _COLUMNS)}) ON CONFLICT (event_id) DO NOTHING")
_SELECT = text(f"""
    SELECT seq, {', '.join(_COLUMNS)}, recorded_at FROM identity_audit_events
    WHERE (CAST(:event_type AS text) IS NULL OR event_type = :event_type)
      AND (CAST(:outcome AS text) IS NULL OR outcome = :outcome)
      AND (CAST(:subject AS text) IS NULL OR subject_id = :subject)
      AND (CAST(:since AS timestamptz) IS NULL OR occurred_at >= :since)
      AND (CAST(:before AS bigint) IS NULL OR seq < :before)
    ORDER BY seq DESC LIMIT :limit
""")  # noqa: S608 - fixed names


def audit_engine(settings: Settings) -> Engine:
    url = lane_settings(settings, settings.operational_database_name).database_url
    return create_engine(url, pool_size=1, max_overflow=2, pool_pre_ping=True, connect_args={"connect_timeout": 3})


def deliver(audit: IdentityAudit, engine: Engine) -> int:
    """Store every waiting event. A database that does not answer leaves them where they are."""
    audit.settle()
    stored = 0
    for path in audit.spool.batches():
        rows = read_batch(path)
        try:
            with engine.begin() as connection:
                for row in rows:
                    connection.execute(_INSERT, {name: row.get(name) for name in _COLUMNS})
        except (DataError, IntegrityError):
            # Not a database that is down but a file that something changed: keep it, and let the others pass.
            path.rename(path.with_suffix(".rejected"))
            get_logger("pados.identity").error("identity.audit.batch_rejected", events=len(rows))
            continue
        path.unlink(missing_ok=True)
        stored += len(rows)
    return stored


def list_events(engine: Engine, *, event_type: str | None = None, outcome: str | None = None,
                subject: str | None = None, since: datetime | None = None, before: int | None = None,
                limit: int = 50) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(_SELECT, {"event_type": event_type, "outcome": outcome, "subject": subject,
                                            "since": since, "before": before, "limit": limit}).mappings()
        return [{**row, "event_id": str(row["event_id"]), "occurred_at": row["occurred_at"].isoformat(),
                 "recorded_at": row["recorded_at"].isoformat()} for row in rows]


def _ended_by_itself(record: Any, binding: str, idle_timeout: Any, now: datetime) -> tuple[datetime, str] | None:
    if record.revoked_at is not None:
        return None
    if record.binding != binding:
        return now, "CONTROL_TOKEN_CHANGED"
    idle_end = record.last_seen_at + idle_timeout
    end, reason = min((record.expires_at, "LIFETIME"), (idle_end, "IDLE"))
    return (end, reason) if end <= now else None


def expired_sessions(service: IdentityService, state: StoreState) -> list[AuditEvent]:
    """One event per session that ended without anyone ending it; the same session always gives the same event id."""
    binding, now = control_binding(service.store.server_key(), service.settings.control_api_token_hash), service.clock()
    events = []
    for kind, sessions in (("device_id", state.sessions), ("actor_id", state.actor_sessions)):
        for key, record in sessions.items():
            ended = _ended_by_itself(record, binding, service.idle_timeout, now)
            if ended is not None:
                subject = {kind: getattr(record, kind)}
                events.append(AuditEvent(EventType.SESSION_EXPIRED, reason=ended[1], session_ref=session_ref(key),
                                         event_id=uuid5(_EXPIRY_NAMESPACE, key), occurred_at=ended[0], **subject))
    return events


class AuditDelivery:
    def __init__(self, service: IdentityService, engine: Engine) -> None:
        self._service, self.engine = service, engine
        self._known: set[UUID | None] = set()
        self._lock = threading.Lock()

    def find_expired(self) -> None:
        if not self._service.enabled or not self._service.store.path.exists():
            return
        try:
            with self._service.store.locked():
                found = expired_sessions(self._service, self._service.store.load())
        except IdentityError:  # the store reports its own failure where it is used
            return
        new = [event for event in found if event.event_id not in self._known]
        self._known = {event.event_id for event in found}
        self._service.audit.ended(*new)

    def run_once(self) -> int:
        """Deliver now. Returns how many events were stored; raises ``SQLAlchemyError`` when the database is away."""
        with self._lock:
            return deliver(self._service.audit, self.engine)

    def waiting_bytes(self) -> int:
        return self._service.audit.spool.pending_bytes()

    def loop(self, stop: threading.Event, interval: float) -> None:
        rounds, reachable = 0, True
        while not stop.wait(interval):
            try:
                if rounds % EXPIRY_CHECK_EVERY == 0:
                    self.find_expired()
                rounds += 1
                self.run_once()
                reachable = True
            except (SQLAlchemyError, OSError) as error:
                if reachable:  # once per outage; the events stay in the spool
                    get_logger("pados.identity").warning("identity.audit.delivery_waits", error_type=type(error).__name__)
                reachable = False


Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def audit_lifespan(settings: Settings, inner: Lifespan | None, *, interval: float = DELIVERY_SECONDS) -> Lifespan:
    """Deliver while the server runs. What is left when it stops waits in the spool for the next start."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        service: IdentityService | None = getattr(app.state, "pados_identity", None)
        if service is None:
            service = IdentityService(settings)
        engine, stop = audit_engine(settings), threading.Event()
        delivery = app.state.pados_identity_audit = AuditDelivery(service, engine)
        thread = threading.Thread(target=delivery.loop, args=(stop, interval),
                                  name="pados-identity-audit", daemon=True)
        thread.start()
        try:
            if inner is None:
                yield
            else:
                async with inner(app):
                    yield
        finally:
            stop.set()
            await asyncio.to_thread(thread.join, 10)
            service.audit.settle(everything=True)
            engine.dispose()

    return lifespan
