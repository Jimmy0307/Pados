# SPDX-License-Identifier: AGPL-3.0-only
"""Look through a folder whose paths can be longer than Windows allows by default.

Without a setting of the computer, a path of 260 characters is "not found", and so is what lies in a folder of 248. Windows takes a path that
begins with ``\\\\?\\`` as it is written: up to 32767 characters, and names that it reads as something else in a usual path mean themselves
(``nul`` and ``con`` are devices there, and a dot at the end is dropped). So a name that was found in a folder is never changed (``deep``), and
only the folder that somebody typed is read as Windows reads it, once, where it comes in (``given``)."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

LONGEST = 32767
_AS_WRITTEN = "\\\\?\\"


def given(path: Path) -> Path:
    """The folder that Windows means by a path that came from outside, such as ``PADOS_HOME`` with a dot at its end."""
    if sys.platform != "win32" or str(path).startswith("\\\\?\\"):
        return path
    text = os.path.abspath(path)
    return path if text.startswith("\\\\.\\") else Path(text)  # a device is no folder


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


def walk(folder: str | os.PathLike[str]) -> Iterator[tuple[str, list[str], list[str]]]:
    """``os.walk`` that stays inside: os.walk and Path.rglob of Python 3.12 go into junctions, also when links are not to be followed. A link
    to a folder is not named. ``folder`` itself may be one."""
    for here, folders, files in os.walk(folder):
        folders[:] = [name for name in folders if not (os.path.islink(place := os.path.join(here, name)) or os.path.isjunction(place))]
        yield here, folders, files


__all__ = ["LONGEST", "below", "deep", "given", "is_link", "walk"]
