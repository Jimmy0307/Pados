# SPDX-License-Identifier: AGPL-3.0-only
"""The durable record of who was let in, who was refused and whose access ended.

An event goes first to an owner-only file (the spool) beside the identity store, and from there to the append-only
table ``identity_audit_events`` (``audit_store``). So signing in does not wait for PostgreSQL, and a database that is
down loses nothing.

What happens when an event cannot be written is decided per event:

* granting access fails closed: a pairing code, a paired device, a sign-in, a step-up or an enrollment that cannot be
  recorded is not given (``IDENTITY_AUDIT_UNAVAILABLE``);
* ending or refusing access fails open: a revocation, a logout, an expiry or a refusal always takes effect. The missing
  event is counted in ``pados_identity_audit_dropped_total`` and logged.

Refusals come from outside, so they are bounded twice: per kind and reason, one event at once and then one with the
number of repetitions per ``WINDOW``; and they may fill only half of the spool, so that they can never use up the room
that granting access needs. No event holds a token, a code, a session id or a network address.
"""
from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from pados.identity import fs_security
from pados.identity.errors import IDENTITY_AUDIT_UNAVAILABLE, IdentityError
from pados.lifecycle import durable
from pados.lifecycle.fswalk import FsPolicyError, is_link
from pados.lifecycle.locking import exclusive_lock
from pados.logging_config import get_logger
from pados.operability.metrics import METRICS

SPOOL_DIRECTORY = "audit"
SPOOL_BYTES = 4 * 1024 * 1024
WINDOW = timedelta(minutes=10)
_ACTIVE, _LOCK, _BATCH = "events.jsonl", ".lock", re.compile(r"^batch-[0-9]{20}-[0-9a-f]{8}\.jsonl$")
_DAMAGED = UUID("0c0f9a52-7f0b-4c3c-8f43-6ad1c1a3f8a1")
_REASON = re.compile(r"^[A-Z][A-Z0-9_]{1,95}$")
_SESSION_REF = re.compile(r"[0-9a-f]{12}")  # as the table checks it


class EventType(StrEnum):
    PAIRING_CODE_CREATED = "PAIRING_CODE_CREATED"
    DEVICE_PAIRED = "DEVICE_PAIRED"
    DEVICE_REVOKED = "DEVICE_REVOKED"
    SESSION_CREATED = "SESSION_CREATED"
    SESSION_REVOKED = "SESSION_REVOKED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    SSO_SIGN_IN = "SSO_SIGN_IN"
    REMOTE_SIGN_IN = "REMOTE_SIGN_IN"
    REMOTE_SESSION_CREATED = "REMOTE_SESSION_CREATED"
    REMOTE_JOB_CONTROL = "REMOTE_JOB_CONTROL"
    STEP_UP_REQUESTED = "STEP_UP_REQUESTED"
    STEP_UP_VERIFIED = "STEP_UP_VERIFIED"
    ENROLLMENT_STARTED = "ENROLLMENT_STARTED"
    ENROLLMENT_DESCRIBED = "ENROLLMENT_DESCRIBED"
    KEY_REGISTERED = "KEY_REGISTERED"
    KEY_CONFIRMED = "KEY_CONFIRMED"
    KEY_RENAMED = "KEY_RENAMED"
    KEY_REVOKED = "KEY_REVOKED"
    RESULT_DECIDED = "RESULT_DECIDED"
    AUDIT_SPOOL_DAMAGED = "AUDIT_SPOOL_DAMAGED"


# Refused after the sign-in: the actor is one of the configuration and not made up, so each has a count of its own.
_SIGNED_IN = frozenset({EventType.REMOTE_JOB_CONTROL})


class Outcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    REFUSED = "REFUSED"
    FAILED = "FAILED"  # it was recorded as given, and then could not be completed


@dataclass(frozen=True)
class AuditEvent:
    event_type: EventType
    outcome: Outcome = Outcome.SUCCEEDED
    reason: str | None = None
    device_id: str | None = None
    actor_id: str | None = None
    provider_id: str | None = None
    session_ref: str | None = None
    surface: str = "LOCAL"
    occurrences: int = 1
    event_id: UUID | None = None  # set by the caller only when the same event may be found twice
    occurred_at: datetime | None = None


def session_ref(session_key: str) -> str:
    """A short name for a session: the start of the stored hash, never of the session id itself."""
    return session_key[:12]


def _row(event: AuditEvent, now: datetime) -> dict[str, Any]:
    subject = ("DEVICE", event.device_id) if event.device_id else ("ACTOR", event.actor_id) if event.actor_id else (None, None)
    reason = event.reason if event.reason is None or _REASON.fullmatch(event.reason) else "UNSPECIFIED"
    # Anything else could be a session id itself. It must not reach the disk, and the event matters more than the name.
    session = event.session_ref if event.session_ref and _SESSION_REF.fullmatch(event.session_ref) else None
    return {"event_id": str(event.event_id or uuid4()), "occurred_at": (event.occurred_at or now).isoformat(),
            "event_type": event.event_type.value, "outcome": event.outcome.value, "reason": reason,
            "subject_kind": subject[0], "subject_id": subject[1][:128] if subject[1] else None,
            "provider_id": event.provider_id[:128] if event.provider_id else None, "session_ref": session,
            "surface": event.surface, "occurrences": event.occurrences}


@dataclass(frozen=True)
class _Repeated:
    since: datetime
    event: AuditEvent
    count: int


class Spool:
    """An owner-only directory with one growing file and the batches taken from it for delivery."""

    def __init__(self, store_directory: Path, *, limit: int = SPOOL_BYTES) -> None:
        self._parent, self.directory, self.limit = store_directory, store_directory / SPOOL_DIRECTORY, limit

    def _prepare(self) -> None:
        for directory in (self._parent, self.directory):
            if not directory.exists():
                fs_security.make_private_directory(directory)
                durable.flush_directory(directory.parent)
        if is_link(os.lstat(self.directory)) or fs_security.problem(self.directory) is not None:
            raise OSError("the audit spool is not private")

    def _files(self) -> list[Path]:
        return sorted(path for path in self.directory.iterdir() if path.name == _ACTIVE or _BATCH.fullmatch(path.name))

    def _open(self) -> int:
        """The growing file itself. Windows has no ``O_NOFOLLOW``, so what was opened is compared with the name."""
        path = self.directory / _ACTIVE
        if os.path.lexists(path) and is_link(os.lstat(path)):
            raise OSError("the audit spool file is a link")
        flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags, 0o600)
        try:
            opened, named = os.fstat(descriptor), os.lstat(path)
            if is_link(named) or not os.path.samestat(opened, named) or opened.st_nlink != 1:
                raise OSError("the audit spool file is a link")
        except OSError:
            os.close(descriptor)
            raise
        return descriptor

    def append(self, rows: Iterable[dict[str, Any]], *, share: float = 1.0) -> None:
        """Write the rows durably or raise ``OSError``. ``share`` is the part of the limit these rows may fill."""
        data = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows).encode("utf-8")
        try:
            self._prepare()
            with exclusive_lock(self.directory / _LOCK):
                if sum(path.stat().st_size for path in self._files()) + len(data) > self.limit * share:
                    raise OSError("the audit spool is full")
                descriptor = self._open()
                try:
                    start = os.fstat(descriptor).st_size
                    if start and os.lseek(descriptor, -1, os.SEEK_END) >= 0 and os.read(descriptor, 1) != b"\n":
                        data = b"\n" + data  # a crash cut the last line off; it must not swallow this one
                    if os.write(descriptor, data) != len(data):
                        os.ftruncate(descriptor, start)
                        raise OSError("the audit spool was not written")
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                if not start:  # the first event of a new file: its name has to last as well
                    durable.flush_directory(self.directory)
        except (fs_security.StoreInsecure, FsPolicyError) as exc:
            raise OSError("the audit spool is not usable") from exc

    def batches(self) -> list[Path]:
        """Everything that waits for delivery, oldest first. New events go to a new file from here on."""
        if not self.directory.is_dir():
            return []
        try:
            with exclusive_lock(self.directory / _LOCK):
                active = self.directory / _ACTIVE
                if active.exists() and active.stat().st_size:
                    now = int(datetime.now(UTC).timestamp() * 1_000_000)
                    active.rename(self.directory / f"batch-{now:020d}-{uuid4().hex[:8]}.jsonl")
                    durable.flush_directory(self.directory)
                return [path for path in self._files() if path.name != _ACTIVE]
        except FsPolicyError as exc:
            raise OSError("the audit spool is not usable") from exc

    def pending_bytes(self) -> int:
        try:
            return sum(path.stat().st_size for path in self._files())
        except OSError:
            return 0


def read_batch(path: Path) -> list[dict[str, Any]]:
    """The events of a batch. Lines that a crash cut off become one event that says how many were lost."""
    rows, damaged = [], 0
    for line in path.read_bytes().splitlines():
        try:
            row = json.loads(line)
            UUID(row["event_id"])
            rows.append(row)
        except (ValueError, KeyError, TypeError):
            damaged += 1
    if damaged:
        rows.append(_row(AuditEvent(EventType.AUDIT_SPOOL_DAMAGED, Outcome.FAILED, occurrences=damaged,
                                    event_id=uuid5(_DAMAGED, path.name)), datetime.now(UTC)))
    return rows


class IdentityAudit:
    def __init__(self, store_directory: Path, *, clock: Callable[[], datetime] | None = None,
                 spool: Spool | None = None) -> None:
        self.spool = spool or Spool(store_directory)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._repeated: dict[tuple[str, str | None, str, str | None], _Repeated] = {}
        self._lock = threading.Lock()

    def _dropped(self, events: Iterable[AuditEvent]) -> None:
        for event in events:
            METRICS.inc("pados_identity_audit_dropped_total", {"event_type": event.event_type.value})
            get_logger("pados.identity").error("identity.audit.dropped", event_type=event.event_type.value,
                                               outcome=event.outcome.value, reason=event.reason)

    def granted(self, *events: AuditEvent) -> None:
        """Record access before it is given; refuse to give it when that is impossible."""
        try:
            self.spool.append([_row(event, self._clock()) for event in events])
        except OSError:
            self._dropped(events)
            raise IdentityError(IDENTITY_AUDIT_UNAVAILABLE) from None

    @contextmanager
    def granting(self, *events: AuditEvent) -> Iterator[None]:
        """``granted``, then the block that gives the access. When it fails, a FAILED event takes the grant back."""
        self.granted(*events)
        try:
            yield
        except BaseException:
            self.ended(*(replace(event, outcome=Outcome.FAILED, reason="NOT_COMPLETED") for event in events))
            raise

    def ended(self, *events: AuditEvent) -> None:
        """Record what already took effect. Never raises."""
        if not events:
            return
        try:
            self.spool.append([_row(event, self._clock()) for event in events])
        except OSError:
            self._dropped(events)

    def refused(self, event: AuditEvent) -> None:
        """Record a refusal: the first at once, repetitions as one event per window. Never raises."""
        now = self._clock()
        key = (event.event_type.value, event.reason, event.surface, event.actor_id if event.event_type in _SIGNED_IN else None)
        event = replace(event, outcome=Outcome.REFUSED)
        with self._lock:
            known = self._repeated.get(key)
            if known is not None and now - known.since < WINDOW:
                self._repeated[key] = replace(known, count=known.count + 1)
                return
            due = self._summary(known)
            self._repeated[key] = _Repeated(now, event, 0)
        self._append_refusals([*due, event])

    @staticmethod
    def _summary(known: _Repeated | None) -> list[AuditEvent]:
        # Only what is common to all repetitions: the single subjects differ and may be made up by the caller.
        named = known.event.actor_id if known is not None and known.event.event_type in _SIGNED_IN else None
        return [AuditEvent(known.event.event_type, Outcome.REFUSED, known.event.reason, surface=known.event.surface,
                           actor_id=named, occurrences=known.count)] if known is not None and known.count else []

    def settle(self, *, everything: bool = False) -> None:
        """Write the repetitions whose window is over (all of them when the server stops)."""
        now = self._clock()
        with self._lock:
            over = [key for key, item in self._repeated.items() if everything or now - item.since >= WINDOW]
            due = [event for key in over for event in self._summary(self._repeated.pop(key))]
        self._append_refusals(due)

    def _append_refusals(self, events: list[AuditEvent]) -> None:
        if not events:
            return
        try:
            self.spool.append([_row(event, self._clock()) for event in events], share=0.5)
        except OSError:
            self._dropped(events)

