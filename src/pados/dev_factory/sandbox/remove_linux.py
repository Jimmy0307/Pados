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
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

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
    def __init__(self, top: int, until: float) -> None:
        self.top, self.until = top, until
        self.waiting: list[str] = []  # folders in ``top``
        self.problem: OSError | None = None

    def _in_time(self) -> None:
        if time.monotonic() > self.until:
            raise TimeoutError("REMOVAL_TOOK_TOO_LONG")

    def _take(self, name: str, here: int) -> None:
        """Removes a file or a link. A folder moves up into ``top``, so neither the number of open folders nor a recursion can grow
        with the depth."""
        try:
            os.unlink(name, dir_fd=here)  # never a folder, and never what a link names
            return
        except IsADirectoryError:
            pass
        if here == self.top:
            self.waiting.append(name)
            return
        with _opened(name, here):  # a folder without rights can not be moved
            pass
        moved = uuid4().hex
        os.rename(name, moved, src_dir_fd=here, dst_dir_fd=self.top)
        self.waiting.append(moved)

    def _empty(self, here: int) -> None:
        names = []
        with os.scandir(here) as entries:
            for entry in entries:
                self._in_time()
                names.append(entry.name)
        for name in names:
            self._in_time()
            try:
                self._take(name, here)
            except FileNotFoundError:
                continue
            except OSError as exc:  # the others can still be removed
                self.problem = exc

    def _remove(self, name: str) -> None:
        try:
            with _opened(name, self.top) as here:
                self._empty(here)
            os.rmdir(name, dir_fd=self.top)
        except NotADirectoryError:  # it became a link
            os.unlink(name, dir_fd=self.top)

    def run(self) -> None:
        self._empty(self.top)
        while self.waiting:
            try:
                self._remove(self.waiting.pop())
            except FileNotFoundError:
                continue
            except TimeoutError:
                raise
            except OSError as exc:
                self.problem = exc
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
