# SPDX-License-Identifier: AGPL-3.0-only
"""How much a contained run may write.

A program in an AppContainer writes only into the folder that Windows gives its container (Tesseract needs it), and that
folder has no size limit of its own. The bytes the job wrote count, and so does the size of the folder, because a file
that is mapped into memory grows without a counted write. A file and a folder can have more than one stream of data
(``name:stream``), which no listing shows, so all of them are added up. Checked four times a second, so a fast disk gets
somewhat past the limit before the run ends; the folder goes with the container. Every stream counts as a file, because
thousands of empty ones would make the measurement itself slow.

Behind this, a run ends when the disk itself is nearly full and lost much since the start (``disk_full``). Another program
may have done that, so it is a failure of its own."""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import time
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any, Final

MAX_WRITTEN: Final = 256 * 1024 * 1024
MAX_FILES: Final = 2000
CHECK_SECONDS: Final = 0.25
MIN_FREE: Final = 1024 * 1024 * 1024
_NO_MORE, _GONE, _DENIED = 38, frozenset({2, 3}), 5
_ANY_NAME: Final = "\\\\?\\"  # Windows then opens every name as it is, also one that ends with a dot


class _Stream(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int64), ("name", ctypes.c_wchar * 296)]


@cache
def _kernel() -> Any:
    lib = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    lib.FindFirstStreamW.restype = ctypes.c_void_p
    lib.FindFirstStreamW.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    lib.FindNextStreamW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.FindClose.argtypes = [ctypes.c_void_p]
    return lib


def _last_error() -> int:
    return int(getattr(ctypes, "get_last_error")())


def _streams(path: str) -> Iterator[int]:
    """The size of every stream of a file or a folder, the usual one included, as it is now, also while it is open and mapped."""
    lib, found = _kernel(), _Stream()
    handle = lib.FindFirstStreamW(path, 0, ctypes.byref(found), 0)
    if handle in (None, ctypes.c_void_p(-1).value):
        if (code := _last_error()) != _NO_MORE:  # a folder has none
            raise OSError(None, "FindFirstStreamW", None, code)
        return
    try:
        while True:
            yield found.size
            if not lib.FindNextStreamW(handle, ctypes.byref(found)):
                if (code := _last_error()) != _NO_MORE:
                    raise OSError(None, "FindNextStreamW", None, code)
                return
    finally:
        lib.FindClose(handle)


def _size(path: str, files: int) -> tuple[int, int]:
    """The bytes and the number of the streams, counted no further than the limits need. ``files`` were found before."""
    if sys.platform != "win32":
        return os.stat(path, follow_symlinks=False).st_size, 1
    for again in (True, False):
        size = count = 0
        try:
            for one in _streams(path):
                size, count = size + one, count + 1
                if size > MAX_WRITTEN or files + count > MAX_FILES:
                    break
            return size, count
        except OSError as exc:
            code = getattr(exc, "winerror", None)
            if code in _GONE:  # deleted meanwhile
                return 0, 0
            if code != _DENIED or not again:
                raise
            time.sleep(0.02)  # a file that is just being deleted is closed to everybody for a moment
    raise AssertionError


def _too_big(folder: Path) -> bool:
    """What can not be listed or measured counts as too big: only a program that hides something closes it."""
    root = f"{_ANY_NAME}{folder.absolute()}"
    waiting = [root]
    try:
        size, files = _size(root, 0) if sys.platform == "win32" else (0, 0)
    except OSError:
        return True
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    folder_inside = entry.is_dir(follow_symlinks=False) and not entry.is_junction()
                    if folder_inside:
                        waiting.append(entry.path)
                    more, streams = _size(entry.path, files) if sys.platform == "win32" or not folder_inside else (0, 0)
                    size, files = size + more, files + max(streams, 1)
                    if size > MAX_WRITTEN or files > MAX_FILES:
                        return True
        except FileNotFoundError:  # the run just deleted it
            continue
        except OSError:
            return True
    return False


def free_space(folder: Path | None) -> int:
    return shutil.disk_usage(folder).free if folder is not None else 0


def wrote_too_much(written: int, folder: Path | None) -> bool:
    return written > MAX_WRITTEN or (folder is not None and _too_big(folder))


def disk_full(folder: Path | None, free_before: int) -> bool:
    """``free_before``: the free space of the disk when the run began. Other programs write too, so a disk that only gets
    fuller ends nothing."""
    free = free_space(folder)
    return folder is not None and free < MIN_FREE and free_before - free > MAX_WRITTEN
