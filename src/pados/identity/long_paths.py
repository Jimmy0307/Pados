# SPDX-License-Identifier: AGPL-3.0-only
"""Look through a folder whose paths can be longer than Windows allows by default.

Without a setting of the computer, a path of 260 characters is "not found", and so is what lies in a folder of 248. Windows takes a path that
begins with ``\\\\?\\`` as it is written: up to 32767 characters, and names that end with a dot or a space mean themselves."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

LONGEST = 32767
_AS_WRITTEN = "\\\\?\\"


def deep(path: str | os.PathLike[str]) -> str:
    """The same place, for a call of the system. Messages and stored paths keep the usual form."""
    text = os.fspath(path)
    if sys.platform != "win32" or text.startswith(_AS_WRITTEN):
        return text
    text = text.replace("/", "\\")
    if not os.path.isabs(text) or {".", ".."} & set(text.split("\\")):
        text = os.path.abspath(text)
    return f"{_AS_WRITTEN}UNC{text[1:]}" if text.startswith("\\\\") else f"{_AS_WRITTEN}{text}"


def is_link(entry: os.DirEntry[str]) -> bool:
    return entry.is_symlink() or entry.is_junction()


def below(folder: Path, skip: Callable[[Path], bool] = lambda _: False) -> Iterator[tuple[Path, os.DirEntry[str]]]:
    """Everything inside, a folder before its content. A link is named and never followed. ``skip``: folders not to look into."""
    waiting = [folder]
    while waiting:
        inside = waiting.pop()
        with os.scandir(deep(inside)) as entries:
            for entry in entries:
                path = inside / entry.name
                yield path, entry
                if not is_link(entry) and entry.is_dir(follow_symlinks=False) and not skip(path):
                    waiting.append(path)


__all__ = ["LONGEST", "below", "deep", "is_link"]
