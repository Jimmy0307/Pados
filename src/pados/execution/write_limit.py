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
_ANY_NAME: Final = "\\\\?\\"  # Windows then opens every name as it is, also one that ends with a dot


def _size(entry: os.DirEntry[str]) -> int:
    try:
        return os.stat(entry.path, follow_symlinks=False).st_size  # a listing shows the size of an open file late
    except OSError:  # deleted meanwhile, or closed to everybody
        return entry.stat(follow_symlinks=False).st_size


def _too_big(folder: Path) -> bool:
    """A folder that can not be listed counts as too big: only a program that hides something closes one."""
    size = files = 0
    waiting = [f"{_ANY_NAME}{folder.absolute()}"]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    files += 1
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                        waiting.append(entry.path)
                    else:
                        size += _size(entry)
                    if size > MAX_WRITTEN or files > MAX_FILES:
                        return True
        except FileNotFoundError:  # the run just deleted it
            continue
        except OSError:
            return True
    return False


def wrote_too_much(written: int, folder: Path | None) -> bool:
    return written > MAX_WRITTEN or (folder is not None and _too_big(folder))
