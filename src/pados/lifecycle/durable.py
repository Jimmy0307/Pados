# SPDX-License-Identifier: AGPL-3.0-only
"""Make the names in a directory durable, on Windows too.

Flushing a file saves its bytes. A new or changed name is part of the directory, which has to be flushed by itself:
``fsync`` of the directory on POSIX, ``FlushFileBuffers`` on a directory handle on Windows (NTFS writes its metadata
log up to that point). A caller that deletes the only other copy, or that promises a record is kept, must do this first.

``fswalk.fsync_directory`` does nothing on Windows; its callers accept that. This one raises ``OSError`` when the file
system cannot do it, so that the caller can keep what it was about to delete.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from pados.lifecycle.fswalk import fsync_directory

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _GENERIC_WRITE = 0x40000000
    _SHARE_ALL = 0x7  # read, write and delete: other programs keep working in the directory
    _OPEN_EXISTING = 3
    _BACKUP_SEMANTICS = 0x02000000  # without it a directory cannot be opened
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _kernel32.FlushFileBuffers.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def _flush(path: Path) -> None:
        handle = _kernel32.CreateFileW(str(path), _GENERIC_WRITE, _SHARE_ALL, None, _OPEN_EXISTING,
                                       _BACKUP_SEMANTICS, None)
        if handle == _INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not _kernel32.FlushFileBuffers(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _kernel32.CloseHandle(handle)
else:
    def _flush(path: Path) -> None:
        fsync_directory(path)


def flush_directory(path: Path) -> None:
    """Return only when every name now in ``path`` would survive a power loss, else raise ``OSError``."""
    _flush(path)


def flush_tree(root: Path) -> None:
    """Every directory below ``root`` and ``root`` itself, the deepest first. Files must have been flushed before."""
    for directory, _, _ in os.walk(root, topdown=False):
        flush_directory(Path(directory))
