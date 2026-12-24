# SPDX-License-Identifier: AGPL-3.0-only
"""The one reservation book of this machine account, built from the settings."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout
from pados.exclusive_inference.config import ExclusiveError
from pados.exclusive_inference.control import SessionState, owner_alive
from pados.exclusive_inference.live import running_model, session_store
from pados.providers.execution_binding import BoundExecution
from pados.providers.selection import record_endpoint
from pados.runtime_plane.reservations import (
    ACTIVE,
    MEASUREMENT_HOLDS_GPU,
    Demand,
    Limits,
    ReservationBook,
    ReservationRefused,
)


def exclusive_session_active() -> bool:
    """Whether Exclusive Inference Mode holds the machine now. An unreadable record counts as active."""
    try:
        state = session_store().load()
    except (ExclusiveError, OSError, ValueError):
        return True
    return state is not None and owner_alive(state)


def exclusive_admits(demand: Demand) -> bool:
    """Whether the running exclusive session itself serves exactly this model at this address."""
    served = running_model()
    return served is not None and demand.endpoint is not None and demand.model == served.model \
        and record_endpoint(demand.endpoint) == record_endpoint(served.endpoint)


def reservation_book(settings: Settings) -> ReservationBook:
    path = Path(settings.providers_setup_path).resolve().parent / "reservations.json"
    return ReservationBook(path, Limits(per_gpu=max(1, settings.local_llm_concurrency),
                                        queue_length=settings.model_queue_length,
                                        wait_seconds=float(settings.model_queue_wait_seconds)),
                           exclusive=exclusive_session_active, admitted=exclusive_admits)


def session_obstacle(settings: Settings) -> str | None:
    """Why the book would refuse an exclusive session now, or None. For the check before a start; it reserves nothing."""
    try:
        held = any(t.exclusive and t.state == ACTIVE for t in reservation_book(settings).snapshot())
    except (ReservationRefused, StoreLockTimeout) as exc:
        return exc.code
    return MEASUREMENT_HOLDS_GPU if held else None


def session_claim(settings: Settings) -> Callable[[Callable[[], SessionState]], SessionState]:
    """How an exclusive session records itself: never while a measurement runs (``ReservationBook.claim_for_session``)."""
    def claim(begin: Callable[[], SessionState]) -> SessionState:
        try:
            return reservation_book(settings).claim_for_session(begin)
        except (ReservationRefused, StoreLockTimeout) as exc:
            raise ExclusiveError(exc.code) from None

    return claim


def demand_of(bound: BoundExecution, purpose: str, *, attempts: int = 1) -> Demand:
    chosen = bound.selection
    return Demand(provider_id=chosen.provider_id if chosen else "ollama-local", model=bound.runtime_ref,
                  purpose=purpose, hold_seconds=float(bound.timeout_seconds * attempts),
                  per_provider=chosen.per_provider if chosen else 1,
                  memory_mib=0 if bound.model_resident else bound.memory_mib, free_mib=bound.free_mib,
                  endpoint=bound.endpoint)
