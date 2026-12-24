# SPDX-License-Identifier: AGPL-3.0-only
"""How much a contained run may write.

A program in an AppContainer writes only into the folder that Windows gives its container (Tesseract needs it), and that
folder has no size limit of its own. The bytes the job wrote count, and so does the size of the folder, because a file
that is mapped into memory grows without a counted write. Checked four times a second, so a fast disk gets somewhat past
the limit before the run ends; the folder goes with the container."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Final

MAX_WRITTEN: Final = 256 * 1024 * 1024
MAX_FILES: Final = 2000
CHECK_SECONDS: Final = 0.25


def _too_big(folder: Path) -> bool:
    size = files = 0
    waiting = [str(folder)]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    files += 1
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                        waiting.append(entry.path)
                    else:  # os.stat: a listing shows the size of an open file late
                        size += os.stat(entry.path, follow_symlinks=False).st_size
                    if size > MAX_WRITTEN or files > MAX_FILES:
                        return True
        except OSError:  # a file that the run just deleted
            continue
    return False


def wrote_too_much(written: int, folder: Path | None) -> bool:
    return written > MAX_WRITTEN or (folder is not None and _too_big(folder))
