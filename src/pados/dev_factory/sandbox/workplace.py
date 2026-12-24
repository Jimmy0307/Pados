# SPDX-License-Identifier: AGPL-3.0-only
"""The working folder of one sandboxed run, and taking away whatever the program left in it.

What ran there may be hostile: read-only files, folders without rights, links to other places, names too long for a path. None of
it may stop the next run, and nothing behind a link is ever touched. Every process of the run has ended before this looks.
"""
from __future__ import annotations

import os
import re
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from pados.connectivity.storage import store_lock

_OWN = re.compile(r"work(?:-[0-9a-f]+)?")  # "work" alone is the name older versions used
_STANDS_FOR_ANOTHER = 0x20000000  # the bit of a reparse tag; a folder kept by a cloud drive has a tag without it
_SELF = {"follow_symlinks": False} if os.chmod in os.supports_follow_symlinks else {}


class LeftoverStays(Exception):
    """A folder of an earlier run can not be removed. ``name`` is the folder below the area."""

    def __init__(self, name: str) -> None:
        super().__init__("LEFTOVER_STAYS")
        self.name = name


def _is_folder(path: str) -> bool:
    """A real folder: neither a link nor a junction, nor anything else on Windows that stands for another place."""
    facts = os.lstat(path)
    return stat.S_ISDIR(facts.st_mode) and not getattr(facts, "st_reparse_tag", 0) & _STANDS_FOR_ANOTHER


def _loosen(path: str) -> None:
    """Gives the owner's rights back. Only for a real folder, or on Windows for the entry itself."""
    os.chmod(path, stat.S_IRWXU, **_SELF)


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        if sys.platform != "win32":
            raise  # there only the folder's rights count, and those were given back
        _loosen(path)  # a read-only file, or a read-only link: Windows changes the link and not what it names
        os.unlink(path)


def _empty(top: str, here: str) -> Iterator[str]:
    """Removes the files of ``here``. Its folders move up beside it, so neither a path nor a recursion can become too long."""
    _loosen(here)
    with os.scandir(here) as entries:
        found = [entry.path for entry in entries]
    for path in found:
        if not _is_folder(path):
            _unlink(path)
            continue
        if here != top:
            _loosen(path)
            moved = os.path.join(top, uuid4().hex)
            os.rename(path, moved)
            path = moved
        yield path


def remove_tree(folder: Path) -> None:
    """Removes ``folder`` with everything in it, or raises ``OSError`` after removing what could be removed."""
    top = os.path.abspath(folder)
    if sys.platform == "win32" and not top.startswith("\\\\"):
        top = f"\\\\?\\{top}"  # also names that end with a dot, and long ones
    if not os.path.lexists(top):
        return
    if not _is_folder(top):
        _unlink(top)
        return
    waiting = [top]
    problem: OSError | None = None
    while waiting:
        here = waiting.pop()
        try:
            waiting.extend(_empty(top, here))
            if here != top:
                os.rmdir(here)
        except OSError as exc:
            problem = exc
    if problem is not None:
        raise problem
    os.rmdir(top)


def _clear(area: Path) -> None:
    for entry in sorted(area.iterdir()):
        if _OWN.fullmatch(entry.name):
            try:
                remove_tree(entry)
            except OSError:
                raise LeftoverStays(entry.name) from None


@contextmanager
def working_folder(area: Path, *, timeout: float) -> Iterator[Path]:
    """A new empty folder for one run of ``area``; only one run at a time (``StoreLockTimeout``).

    What an earlier run left is removed first, and ``LeftoverStays`` says when that is not possible. When only the cleaning after
    this run fails, its result still counts, and the next run tries again."""
    with store_lock(area / "run.lock", timeout=timeout):
        _clear(area)
        work = area / f"work-{uuid4().hex[:8]}"
        work.mkdir()
        try:
            yield work
        finally:
            with suppress(OSError):  # said by the next run
                remove_tree(work)
