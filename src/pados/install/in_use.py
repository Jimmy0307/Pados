# SPDX-License-Identifier: AGPL-3.0-only
"""Which file does another program use so that Windows would refuse to delete it? Looks only: nothing is changed.

A program can have a file open without letting others delete it, or it runs from the file, or has it in its memory like a program (then
no handle has to be open). A file that is only read into memory, or read by a virus scanner that allows a deletion, can be deleted."""
from __future__ import annotations

import ctypes
import os
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

_DELETE, _WRITE_DATA, _SHARE_ALL, _EXISTING = 0x10000, 0x2, 7, 3
_FOLDER_TOO, _THE_LINK_ITSELF = 0x02000000, 0x00200000
_IN_USE = frozenset({32, 33})  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
_PAUSE_SECONDS = 0.5


def refused_by_use(error: OSError) -> bool:
    return getattr(error, "winerror", None) in _IN_USE


def _open_error(path: str, access: int) -> int:
    """0, or why Windows does not open it like this."""
    if sys.platform != "win32":
        return 0
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateFileW(path, access, _SHARE_ALL, None, _EXISTING, _FOLDER_TOO | _THE_LINK_ITSELF, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return ctypes.get_last_error()
    kernel32.CloseHandle(handle)
    return 0


def _is_program(path: str) -> bool:
    try:
        with open(path, "rb") as file:
            return file.read(2) == b"MZ"
    except OSError:
        return False


def _is_used(path: str, folder: bool) -> bool:
    if _open_error(path, _DELETE) in _IN_USE:
        return True
    # A program that runs, or is loaded: Windows opens it for a deletion and refuses only the deletion itself. It refuses to open it for writing.
    return not folder and _open_error(path, _WRITE_DATA) in _IN_USE and _is_program(path)


def _is_link(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _everything(top: Path) -> Iterator[tuple[str, bool]]:
    """Of a link or a junction only itself. os.walk goes into junctions, so they are taken out before it goes down."""
    if _is_link(str(top)) or not top.is_dir():
        yield str(top), top.is_dir()
        return
    for folder, folders, files in os.walk(top):
        yield folder, True
        yield from ((os.path.join(folder, name), False) for name in files)
        links = {name for name in folders if _is_link(os.path.join(folder, name))}
        folders[:] = [name for name in folders if name not in links]
        yield from ((os.path.join(folder, name), True) for name in links)


def first(paths: Iterable[Path]) -> Path | None:
    """The first file or folder, in ``paths`` or below them, that cannot be deleted now because a program uses it. Links are not followed."""
    if sys.platform != "win32":
        return None  # there a file in use can be deleted
    return next((Path(path) for top in paths for path, folder in _everything(top) if _is_used(path, folder)), None)


def wait_until_free(paths: Callable[[], Iterable[Path]], seconds: float) -> Path | None:
    """``None`` as soon as nothing is in use, or what still is after ``seconds``."""
    ends = time.monotonic() + seconds
    while (used := first(paths())) is not None and time.monotonic() < ends:
        time.sleep(_PAUSE_SECONDS)
    return used
