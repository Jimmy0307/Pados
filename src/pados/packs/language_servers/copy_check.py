# SPDX-License-Identifier: AGPL-3.0-only
"""Reads what a server may have written, and compares the copy it saw with the files PADOS put there.

On Linux the server can write in its copy. It may have left a pipe that never ends, a link to a file of this computer or a file of
any size. So nothing is followed on the way, the opened file itself is judged, and never more than expected is read.
"""
from __future__ import annotations

import os
import stat
import sys
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path, PurePosixPath

from pados.dev_factory.tree import is_link


def _open_folder(top: Path, parts: tuple[str, ...]) -> int:
    """Linux: a descriptor of the folder, where no step on the way from ``top`` was a link. ``top`` itself is one of the steps."""
    if sys.platform == "win32":
        raise NotImplementedError
    how = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    found = os.open(top, how)
    for part in parts:
        try:
            deeper = os.open(part, how, dir_fd=found)
        finally:
            os.close(found)
        found = deeper
    return found


def _no_links(top: Path, parts: tuple[str, ...]) -> Path:
    """Windows: the place, after a look that no step is a link or junction. There the server can not write in the copy."""
    place = top
    for part in ("", *parts):
        place = place / part if part else place
        if is_link(place):
            raise OSError("a link")
    return place


def _open_file(top: Path, path: str) -> int:
    parts = PurePosixPath(path).parts
    if sys.platform == "win32":
        return os.open(_no_links(top, parts), os.O_RDONLY | os.O_BINARY)
    folder = _open_folder(top, parts[:-1])
    try:
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
    finally:
        os.close(folder)


def read_plain(top: Path, path: str, limit: int) -> bytes:
    """The bytes of the plain file ``path`` below ``top``, at most ``limit``. ``OSError`` for everything else."""
    opened = _open_file(top, path)
    try:
        facts = os.fstat(opened)
        if not stat.S_ISREG(facts.st_mode) or facts.st_nlink != 1 or facts.st_size > limit:
            raise OSError("not a plain file of the expected size")
        data = bytearray()
        while len(data) <= limit and (piece := os.read(opened, min(1024 * 1024, limit + 1 - len(data)))):
            data += piece
    finally:
        os.close(opened)
    if len(data) > limit:
        raise OSError("not a plain file of the expected size")
    return bytes(data)


def _holds_only(top: Path, folder: str, names: set[str]) -> bool:
    """Whether the folder has exactly these names. Stops at the first other one, so a million added files cost nothing."""
    parts = PurePosixPath(folder).parts
    seen = 0
    if sys.platform == "win32":
        with os.scandir(_no_links(top, parts)) as entries:
            for entry in entries:
                if os.path.normcase(entry.name) not in names:
                    return False
                seen += 1
        return seen == len(names)
    opened = _open_folder(top, parts)
    try:
        with os.scandir(opened) as listed:
            for item in listed:
                if item.name not in names:
                    return False
                seen += 1
    finally:
        os.close(opened)
    return seen == len(names)


def untouched(top: Path, files: Mapping[str, bytes]) -> bool:
    """Whether ``top`` holds exactly ``files``: the same names with the same bytes, nothing more and nothing behind a link."""
    folders: dict[str, set[str]] = {"": set()}
    for path in files:
        pure = PurePosixPath(path)
        for item in (pure, *pure.parents[:-1]):
            above = "" if len(item.parts) == 1 else item.parent.as_posix()
            folders.setdefault(above, set()).add(os.path.normcase(item.name))
    with suppress(OSError, ValueError):
        return all(_holds_only(top, folder, names) for folder, names in folders.items()) and all(
            read_plain(top, path, len(data)) == data for path, data in files.items())
    return False
