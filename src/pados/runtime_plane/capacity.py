# SPDX-License-Identifier: AGPL-3.0-only
"""The one reservation book of this machine account, built from the settings."""
from __future__ import annotations

import os
from pathlib import Path

from pados.config import Settings
from pados.exclusive_inference.config import ExclusiveError
from pados.exclusive_inference.control import StateStore, owner_alive
from pados.install.home import resolve_home
from pados.providers.execution_binding import BoundExecution
from pados.runtime_plane.reservations import Demand, Limits, ReservationBook


def exclusive_session_active() -> bool:
    """Whether Exclusive Inference Mode holds the machine now. An unreadable record counts as active."""
    try:
        state = StateStore(resolve_home(os.environ) / "exclusive-inference").load()
    except (ExclusiveError, OSError, ValueError):
        return True
    return state is not None and owner_alive(state)


def reservation_book(settings: Settings) -> ReservationBook:
    path = Path(settings.providers_setup_path).resolve().parent / "reservations.json"
    return ReservationBook(path, Limits(per_gpu=max(1, settings.local_llm_concurrency),
                                        queue_length=settings.model_queue_length,
                                        wait_seconds=float(settings.model_queue_wait_seconds)),
                           exclusive=exclusive_session_active)


def demand_of(bound: BoundExecution, purpose: str, *, attempts: int = 1) -> Demand:
    chosen = bound.selection
    return Demand(provider_id=chosen.provider_id if chosen else "ollama-local", model=bound.runtime_ref,
                  purpose=purpose, hold_seconds=float(bound.timeout_seconds * attempts),
                  per_provider=chosen.per_provider if chosen else 1,
                  memory_mib=0 if bound.model_resident else bound.memory_mib, free_mib=bound.free_mib)
