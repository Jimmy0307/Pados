# SPDX-License-Identifier: AGPL-3.0-only
"""Reservation of this machine's model capacity before a call, shared by every PADOS process of the account.

One small JSON file under the store lock is the whole mechanism: the API, a worker and a terminal see the same queue.
A ticket belongs to a process (pid and creation time), so a crashed owner's ticket disappears the next time anybody
looks, and a lease bounds even a hung one. The queue is first come, first served per resource and has a fixed length.

What it bounds: calls per provider, calls per GPU, and the memory that calls which are still loading a model will take.
It does not decide whether a model fits on the machine; the measured execution binding does that before a reservation.
It is not a scheduler: it starts nothing and has no knowledge of tasks.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

import psutil  # type: ignore[import-untyped]

from pados.compute_node.line_stream import CancelToken
from pados.connectivity.storage import atomic_write_json, read_json, store_lock

T = TypeVar("T")
SCHEMA = "pados.runtime-reservations.v1"
POLL_SECONDS = 0.2
LEASE_MARGIN_SECONDS = 60.0
WAITING, ACTIVE = "WAITING", "ACTIVE"

MEASUREMENT_HOLDS_GPU = "MEASUREMENT_HOLDS_GPU"
QUEUE_FULL = "MODEL_QUEUE_FULL"
QUEUE_TIMEOUT = "MODEL_QUEUE_TIMEOUT"
EXCLUSIVE_ACTIVE = "EXCLUSIVE_SESSION_ACTIVE"
STORE_UNREADABLE = "RESERVATION_STORE_UNREADABLE"
CANCELLED = "CANCELLED"


class ReservationRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Limits:
    per_gpu: int = 1
    queue_length: int = 8
    wait_seconds: float = 120.0


@dataclass(frozen=True)
class Demand:
    """What one call needs. ``gpu`` is None for a runtime on another machine."""

    provider_id: str
    model: str
    purpose: str
    hold_seconds: float
    per_provider: int = 1
    gpu: str | None = "local-gpu"
    memory_mib: int = 0  # 0 when the model is already loaded
    free_mib: int | None = None  # GPU and RAM together, as last observed; None: not checked
    exclusive: bool = False  # a measurement: no other call may use the GPU at the same time
    endpoint: str | None = None  # of a runtime on this machine; decides whether a running exclusive session admits it


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    provider_id: str
    model: str
    purpose: str
    gpu: str | None
    per_provider: int
    memory_mib: int
    hold_seconds: float
    owner_pid: int
    owner_created: float
    queued_at: float
    state: str = WAITING
    started_at: float | None = None
    expires_at: float = 0.0
    exclusive: bool = False


def process_alive(pid: int, created: float) -> bool:
    try:
        return bool(abs(psutil.Process(pid).create_time() - created) <= 0.01)
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True  # "cannot tell" is never "gone"; the lease still ends it


def _parse(document: Any) -> tuple[Ticket, ...]:
    try:
        if document["schema"] != SCHEMA:
            raise ValueError
        return tuple(Ticket(**item) for item in document["tickets"])
    except (KeyError, TypeError, ValueError):
        raise ReservationRefused(STORE_UNREADABLE) from None


class ReservationBook:
    def __init__(self, path: Path, limits: Limits | None = None, *, exclusive: Callable[[], bool] = lambda: False,
                 admitted: Callable[[Demand], bool] = lambda _: False,
                 clock: Callable[[], float] = time.time, alive: Callable[[int, float], bool] = process_alive) -> None:
        self.path, self.limits = path, limits or Limits()
        self._exclusive, self._admitted, self._clock, self._alive = exclusive, admitted, clock, alive

    def _check_session(self, demand: Demand) -> None:
        """While an exclusive session holds the machine, only the model it runs may be called."""
        if self._exclusive() and not self._admitted(demand):
            raise ReservationRefused(EXCLUSIVE_ACTIVE)

    def read(self) -> tuple[Ticket, ...]:
        """Every ticket whose owner still runs and whose lease has not ended. The caller holds the lock."""
        if not self.path.exists():
            return ()
        try:
            tickets = _parse(read_json(self.path))
        except (OSError, ValueError):
            raise ReservationRefused(STORE_UNREADABLE) from None
        now = self._clock()
        return tuple(t for t in tickets if t.expires_at > now and self._alive(t.owner_pid, t.owner_created))

    def _save(self, tickets: tuple[Ticket, ...]) -> None:
        atomic_write_json(self.path, {"schema": SCHEMA, "tickets": [asdict(t) for t in tickets]})

    def snapshot(self) -> tuple[Ticket, ...]:
        with store_lock(self.path):
            return self.read()

    def _enqueue(self, demand: Demand) -> Ticket:
        me = psutil.Process()
        now = self._clock()
        ticket = Ticket(uuid4().hex, demand.provider_id, demand.model, demand.purpose, demand.gpu, demand.per_provider,
                        demand.memory_mib, demand.hold_seconds, os.getpid(), me.create_time(), now,
                        expires_at=now + self.limits.wait_seconds + LEASE_MARGIN_SECONDS, exclusive=demand.exclusive)
        with store_lock(self.path):
            tickets = self.read()
            if sum(t.state == WAITING for t in tickets) >= self.limits.queue_length:
                raise ReservationRefused(QUEUE_FULL)
            self._save((*tickets, ticket))
        return ticket

    def _blocked(self, ticket: Ticket, tickets: tuple[Ticket, ...], free_mib: int | None) -> bool:
        def shares(other: Ticket) -> bool:
            return other.provider_id == ticket.provider_id or (ticket.gpu is not None and other.gpu == ticket.gpu)

        earlier = tickets[:next(i for i, t in enumerate(tickets) if t.ticket_id == ticket.ticket_id)]
        if any(t.state == WAITING and shares(t) for t in earlier):
            return True
        active = [t for t in tickets if t.state == ACTIVE]
        if sum(t.provider_id == ticket.provider_id for t in active) >= ticket.per_provider:
            return True
        if ticket.gpu is None:
            return False
        neighbours = [t for t in active if t.gpu == ticket.gpu]
        if neighbours and (ticket.exclusive or any(t.exclusive for t in neighbours)):
            return True
        if len(neighbours) >= self.limits.per_gpu:
            return True
        loading = sum(t.memory_mib for t in neighbours if t.model != ticket.model)
        return free_mib is not None and bool(neighbours) and loading + ticket.memory_mib > free_mib

    def _try_start(self, ticket: Ticket, demand: Demand) -> Ticket | None:
        with store_lock(self.path):
            self._check_session(demand)  # under the lock, which a starting session takes as well
            tickets = self.read()
            if all(t.ticket_id != ticket.ticket_id for t in tickets):
                raise ReservationRefused(QUEUE_TIMEOUT)
            if self._blocked(ticket, tickets, demand.free_mib):
                return None
            now = self._clock()
            started = replace(ticket, state=ACTIVE, started_at=now,
                              expires_at=now + ticket.hold_seconds + LEASE_MARGIN_SECONDS)
            self._save(tuple(started if t.ticket_id == ticket.ticket_id else t for t in tickets))
            return started

    def release(self, ticket_id: str) -> None:
        with store_lock(self.path):
            self._save(tuple(t for t in self.read() if t.ticket_id != ticket_id))

    def claim_for_session(self, begin: Callable[[], T]) -> T:
        """Record an exclusive session with ``begin``, unless a call that holds the GPU alone is running. Under the lock in
        which every reservation starts and looks for a session: the two can not pass each other. Nothing is stopped."""
        with store_lock(self.path):
            if any(t.exclusive and t.state == ACTIVE for t in self.read()):
                raise ReservationRefused(MEASUREMENT_HOLDS_GPU)
            return begin()

    @contextmanager
    def reserve(self, demand: Demand, cancel: CancelToken | None = None, *,
                wait_seconds: float | None = None) -> Iterator[Ticket]:
        """Wait for a place, hold it for the block, always give it back. Raises ``ReservationRefused``."""
        stop = cancel or CancelToken()
        self._check_session(demand)
        ticket = self._enqueue(demand)
        try:
            deadline = time.monotonic() + min(self.limits.wait_seconds, wait_seconds or self.limits.wait_seconds)
            while (started := self._try_start(ticket, demand)) is None:
                if time.monotonic() >= deadline:
                    raise ReservationRefused(QUEUE_TIMEOUT)
                if stop.wait(POLL_SECONDS):
                    raise ReservationRefused(stop.reason or CANCELLED)
            yield started
        finally:
            self.release(ticket.ticket_id)
