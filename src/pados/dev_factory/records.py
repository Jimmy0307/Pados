# SPDX-License-Identifier: AGPL-3.0-only
"""Read a run's file while another process may be replacing it.

A file is replaced as a whole, so its content is never half of one. But Windows refuses to open it for the moment of the
replacement, and a stop or a discard must not look like a damaged file, or like none, because of that."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

TRIES, PAUSE_SECONDS = 20, 0.05


def read_record(path: Path) -> Any | None:
    """The document; None when there is no file or it is not JSON. ``OSError`` when it stays closed to us."""
    for left in reversed(range(TRIES)):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        except OSError:
            if left == 0:
                raise
            time.sleep(PAUSE_SECONDS)
    return None
