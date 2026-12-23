# SPDX-License-Identifier: AGPL-3.0-only
"""How many wrong proofs one address may present before the listener stops comparing them (F-12).

Two budgets share one sliding window: one per address and actor name, and a wider one per address, so that trying many
names does not get round the first. There is deliberately no budget per actor over all addresses: anyone who can reach
the listener could then lock the owner out of their own phone. An IPv6 address counts by its /64, because one device
may use every address of that network. Proofs are generated with at least 128 bits, so this limits noise and load; it
is not what makes guessing hopeless.

State is in memory: the listener is one process (``pados.remote.serve``), and a restart starts a new window.
"""
from __future__ import annotations

import ipaddress
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Final

WINDOW_SECONDS: Final = 300.0
FAILURES_PER_ACTOR: Final = 10
FAILURES_PER_SOURCE: Final = 40
MAX_KEYS: Final = 4096  # the oldest key goes first; an address needs one connection per key to push others out
_MAX_NAME: Final = 160

_Key = tuple[str, str]


def source_key(address: str | None) -> str:
    """The address a budget counts by; anything that is not an IP address is one shared source."""
    try:
        parsed = ipaddress.ip_address((address or "").split("%", 1)[0])
    except ValueError:
        return "unknown"
    mapped = getattr(parsed, "ipv4_mapped", None)
    if mapped is not None:
        parsed = mapped
    if parsed.version == 6:
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


class SignInBudget:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic, window: float = WINDOW_SECONDS,
                 per_actor: int = FAILURES_PER_ACTOR, per_source: int = FAILURES_PER_SOURCE) -> None:
        self._clock, self._window = clock, window
        self._limits = (per_actor, per_source)
        self._failures: OrderedDict[_Key, tuple[float, ...]] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _keys(source: str, actor: str | None) -> tuple[_Key, _Key]:
        return (source, f"actor:{(actor or '')[:_MAX_NAME]}"), (source, "any")

    def _recent(self, key: _Key, now: float) -> tuple[float, ...]:
        return tuple(at for at in self._failures.get(key, ()) if now - at < self._window)

    def retry_after(self, source: str, actor: str | None) -> int | None:
        """Seconds until this address may try again, or ``None`` when it may try now."""
        with self._lock:
            now = self._clock()
            waits = [recent[-limit] + self._window - now
                     for key, limit in zip(self._keys(source, actor), self._limits, strict=True)
                     if len(recent := self._recent(key, now)) >= limit]
        return max(1, int(max(waits)) + 1) if waits else None

    def failed(self, source: str, actor: str | None) -> bool:
        """Count one wrong proof. True when it used up a budget, so that the refusal is recorded once."""
        with self._lock:
            now, exhausted = self._clock(), False
            for key, limit in zip(self._keys(source, actor), self._limits, strict=True):
                recent = (*self._recent(key, now), now)[-limit:]
                self._failures[key] = recent
                self._failures.move_to_end(key)
                exhausted = exhausted or len(recent) == limit
            while len(self._failures) > MAX_KEYS:
                self._failures.popitem(last=False)
            return exhausted
