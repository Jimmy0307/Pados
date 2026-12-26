# SPDX-License-Identifier: AGPL-3.0-only
"""Look through a folder whose paths can be longer than Windows allows by default.

Without a setting of the computer, a path of 260 characters is "not found", and so is what lies in a folder of 248. Windows takes a path that
begins with ``\\\\?\\`` as it is written: up to 32767 characters, and names that end with a dot or a space mean themselves. That is right for a
name that was found in a folder, and wrong for a path that somebody typed: Windows drops a dot at the end there."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

LONGEST = 32767
_AS_WRITTEN = "\\\\?\\"


def deep(path: str | os.PathLike[str]) -> str:
    """The place that Windows means by this path, for a call of the system. Messages and stored paths keep the usual form. What has this
    form already is left as it is."""
    text = os.fspath(path)
    if sys.platform != "win32" or text.startswith(_AS_WRITTEN):
        return text
    text = os.path.abspath(text)
    return f"{_AS_WRITTEN}UNC{text[1:]}" if text.startswith("\\\\") else f"{_AS_WRITTEN}{text}"


def is_link(entry: os.DirEntry[str]) -> bool:
    return entry.is_symlink() or entry.is_junction()


def below(folder: Path, skip: Callable[[Path], bool] = lambda _: False) -> Iterator[tuple[Path, os.DirEntry[str]]]:
    """Everything inside, a folder before its content. A link is named and never followed. ``skip``: folders not to look into. The path is
    for people; ``entry.path`` is for the system."""
    waiting = [(folder, deep(folder))]
    while waiting:
        inside, place = waiting.pop()
        with os.scandir(place) as entries:
            for entry in entries:
                path = inside / entry.name
                yield path, entry
                if not is_link(entry) and entry.is_dir(follow_symlinks=False) and not skip(path):
                    waiting.append((path, entry.path))


__all__ = ["LONGEST", "below", "deep", "is_link"]
