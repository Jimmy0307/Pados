# SPDX-License-Identifier: AGPL-3.0-only
"""Which model a running exclusive session serves now. Read only; the session itself writes the record.

"Now" means: the record is readable, the process that owns the session still runs, the server it started still runs, and
the server was verified as ready. Everything else is no model, so that a starting, ending or crashed session offers none.
"""
from __future__ import annotations

import os
from pathlib import Path

from pados.exclusive_inference.config import ExclusiveError
from pados.exclusive_inference.control import Served, StateStore, owner_alive, server_alive
from pados.install.home import resolve_home

SMALL, LARGE = "small", "large"


def session_store() -> StateStore:
    """The session record of this machine account."""
    return StateStore(resolve_home(os.environ) / "exclusive-inference")


def running_model() -> Served | None:
    try:
        state = session_store().load()
    except (ExclusiveError, OSError, ValueError):
        return None
    if state is None or state.served is None or not owner_alive(state) or not server_alive(state):
        return None
    return state.served


def config_file() -> Path:
    """Where the commands and the read-only page look for the configuration when nothing else is named."""
    return session_store().directory / "config.json"


def evaluation_file(tier: str) -> Path:
    """The last quality evaluation of the small or the large model."""
    return session_store().directory / "evaluations" / f"{tier}.json"
