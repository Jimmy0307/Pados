# SPDX-License-Identifier: AGPL-3.0-only
"""How long a join code that nobody used yet is accepted.

``pados node init``, ``code`` and ``rotate`` open the window. The first request with the right credential closes it for
good: from then on the credential is the one of the joined home computer and does not end by itself. The device decides
this, not the code, so changing the text of a code changes nothing.
"""
from __future__ import annotations

import time
from pathlib import Path

from pados.connectivity.storage import atomic_write_json, read_json

JOIN_SECONDS = 3_600.0
JOIN_CODE_EXPIRED = "JOIN_CODE_EXPIRED"


def _now() -> float:
    return time.time()


class JoinWindow:
    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir / "join.json"

    def open(self) -> None:
        atomic_write_json(self.path, {"open_until": _now() + JOIN_SECONDS})

    @property
    def waiting(self) -> bool:
        """Nobody joined since the code was made."""
        return self.path.exists()

    def admits(self) -> bool:
        """Asked with the right credential only."""
        if not self.waiting:
            return True
        document = read_json(self.path)
        until = document.get("open_until") if isinstance(document, dict) else None
        if not isinstance(until, (int, float)) or _now() >= until:
            return not self.waiting  # another request may have closed it at this moment
        self.path.unlink(missing_ok=True)
        return True
