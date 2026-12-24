# SPDX-License-Identifier: AGPL-3.0-only
"""Removing a folder on Linux while a program may still be changing it.

A path that was looked at can name something else a moment later: the program exchanges a folder for a link, and whoever uses the
path again works at the other end of the link. So nothing here uses a path. Every folder is opened without following a link, and
from then on only its descriptor counts: its rights are changed through it, and names are removed or moved in it. A name in an
open folder is only ever removed or moved, which acts on a link itself. The worst such a program can do is to keep its own folder.
A folder it still holds open does not lead it to the new place either: the kernel refuses ``..`` from a folder moved out of a mount.
"""
from __future__ import annotations

import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import islice
from uuid import uuid4

PART = 2000  # names read at a time
_ONLY_NAMED = getattr(os, "O_PATH", 0) | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_READ = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


@contextmanager
def _opened(name: str, parent: int) -> Iterator[int]:
    """The folder ``name`` of ``parent``, with the owner's rights given back. A link is ``NotADirectoryError``.

    A folder without rights can not be read, but it can be named by a descriptor; ``/proc/self/fd`` leads to exactly that one."""
    named = os.open(name, _ONLY_NAMED, dir_fd=parent)
    try:
        os.chmod(f"/proc/self/fd/{named}", stat.S_IRWXU)
        found = os.open(".", _READ, dir_fd=named)
    finally:
        os.close(named)
    try:
        yield found
    finally:
        os.close(found)


class _Removal:
    """Folders move up into ``top`` before they are emptied, so neither the number of open folders nor a recursion can grow with
    the depth. Names are read in parts and removed at once: a try that runs out of time still leaves less than it found."""

    def __init__(self, top: int, until: float) -> None:
        self.top, self.until = top, until
        self.problem: OSError | None = None

    def _in_time(self) -> None:
        if time.monotonic() > self.until:
            raise TimeoutError("REMOVAL_TOOK_TOO_LONG")

    def _names(self, here: int, stuck: set[str]) -> list[str]:
        self._in_time()
        with os.scandir(here) as entries:
            return list(islice((entry.name for entry in entries if entry.name not in stuck), PART))

    def _each(self, here: int, work: Callable[[str], None]) -> None:
        stuck = set[str]()
        while names := self._names(here, stuck):
            for name in names:
                self._in_time()
                try:
                    work(name)
                except FileNotFoundError:
                    continue
                except TimeoutError:
                    raise
                except OSError as exc:  # the others can still be removed
                    self.problem = self.problem or exc  # the first is the cause
                    stuck.add(name)

    def _lift(self, name: str, here: int) -> None:
        """Removes a file or a link, or moves a folder up into ``top``."""
        try:
            os.unlink(name, dir_fd=here)  # never a folder, and never what a link names
            return
        except IsADirectoryError:
            pass
        with _opened(name, here):  # a folder without rights can not be moved
            pass
        os.rename(name, uuid4().hex, src_dir_fd=here, dst_dir_fd=self.top)

    def _remove(self, name: str) -> None:
        try:
            os.unlink(name, dir_fd=self.top)
            return
        except IsADirectoryError:
            pass
        with _opened(name, self.top) as here:
            self._each(here, lambda inner: self._lift(inner, here))
        os.rmdir(name, dir_fd=self.top)

    def run(self) -> None:
        self._each(self.top, self._remove)
        if self.problem is not None:
            raise self.problem


def remove(path: str, until: float) -> None:
    """Removes ``path``, an entry of a folder that no other program writes to."""
    parent = os.open(os.path.dirname(path), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    name = os.path.basename(path)
    try:
        with _opened(name, parent) as top:
            _Removal(top, until).run()
        os.rmdir(name, dir_fd=parent)
    except NotADirectoryError:
        os.unlink(name, dir_fd=parent)
    except FileNotFoundError:
        return
    finally:
        os.close(parent)
