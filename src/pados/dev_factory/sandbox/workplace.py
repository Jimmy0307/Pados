# SPDX-License-Identifier: AGPL-3.0-only
"""The working folder of one sandboxed run, and taking away whatever the program left in it.

What ran there may be hostile: read-only files, folders without rights, links to other places, names too long for a path. It may
even still run, when PADOS was killed a moment ago and the system has not ended it yet. None of it may stop the next run, and
nothing behind a link is ever touched: ``remove_linux.py`` and ``remove_windows.py`` work on open folders and never on a path.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from pados.connectivity.storage import store_lock

REMOVE_SECONDS = 30.0  # for all of an area together; a program that still runs could otherwise keep PADOS busy for ever
LEFT_MAX = 8
LEFTOVER_HELP = (  # not icacls /T: it follows a junction and changes the access of what is behind it
    "PADOS tries again each time, so first restart the computer. If they stay, a program closed them on purpose: do not use it again. Remove them "
    + ('in a terminal opened as administrator: takeown /F "FOLDER" /R /SKIPSL /D Y and then rd /s /q "FOLDER"' if sys.platform == "win32"
       else "with: chmod -R u+rwX FOLDER and then rm -rf FOLDER"))
_OWN = re.compile(r"work(?:-[0-9a-f]+)?")  # "work" alone is the name older versions used


class LeftoverStays(Exception):
    """More than ``LEFT_MAX`` folders of earlier runs can not be removed. ``path`` is the full path of one of them."""

    def __init__(self, path: Path) -> None:
        super().__init__("LEFTOVER_STAYS")
        self.path = path


def remove_tree(folder: Path, *, seconds: float = REMOVE_SECONDS) -> None:
    """Removes ``folder`` with everything in it, or raises ``OSError`` after removing what could be removed. The folder that holds
    it must be one that only PADOS writes to."""
    path, until = os.path.abspath(folder), time.monotonic() + seconds
    if sys.platform == "win32":
        from pados.dev_factory.sandbox.remove_windows import remove

        remove(path, until)
    elif sys.platform == "linux":
        from pados.dev_factory.sandbox.remove_linux import remove

        remove(path, until)
    elif os.path.lexists(path):  # no sandbox there, so nothing hostile ran
        shutil.rmtree(path)


def _clear(area: Path) -> None:
    """What can not be removed stays where it is: every run has a folder with a new name, so it is in nobody's way. The next run
    tries again. Only many of them stop the work, because each may be large."""
    until, left = time.monotonic() + REMOVE_SECONDS, list[Path]()
    for entry in sorted(area.iterdir()):
        if _OWN.fullmatch(entry.name):
            try:
                remove_tree(entry, seconds=until - time.monotonic())
            except OSError:
                left.append(entry)
    if len(left) > LEFT_MAX:
        raise LeftoverStays(Path(os.path.abspath(left[0])))


@contextmanager
def working_folder(area: Path, *, timeout: float) -> Iterator[Path]:
    """A new empty folder for one run of ``area``; only one run at a time (``StoreLockTimeout``).

    What earlier runs left is removed first. When the cleaning after this run fails, its result still counts."""
    with store_lock(area / "run.lock", timeout=timeout):
        _clear(area)
        work = area / f"work-{uuid4().hex[:8]}"
        work.mkdir()
        try:
            yield work
        finally:
            with suppress(OSError):  # the next run tries again
                remove_tree(work)
