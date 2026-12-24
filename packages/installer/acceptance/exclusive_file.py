# SPDX-License-Identifier: AGPL-3.0-only
"""Open files in ways that Python has no words for: ``held`` as the setup program opens ``setup.lock``, for this process alone and gone
when it is closed; ``forget`` so that Windows takes the file out of its memory and reads it from the disk the next time."""
from __future__ import annotations

import contextlib
import ctypes
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import Path

_WRITE, _ALWAYS, _DELETE_ON_CLOSE = 0x40000000, 4, 0x04000000
_READ, _SHARE_ALL, _EXISTING, _NO_BUFFERING = 0x80000000, 7, 3, 0x20000000


def _open(path: Path, access: int, share: int, how: int, flags: int) -> tuple[ctypes.WinDLL, wintypes.HANDLE]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    handle = kernel32.CreateFileW(str(path), access, share, None, how, flags, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise OSError(ctypes.get_last_error(), "not opened", str(path))
    return kernel32, wintypes.HANDLE(handle)


def forget(path: Path) -> None:
    kernel32, handle = _open(path, _READ, _SHARE_ALL, _EXISTING, _NO_BUFFERING)
    kernel32.CloseHandle(handle)


@contextlib.contextmanager
def held(path: Path) -> Iterator[None]:
    kernel32, handle = _open(path, _WRITE, 0, _ALWAYS, _DELETE_ON_CLOSE)
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)
