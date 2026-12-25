# SPDX-License-Identifier: AGPL-3.0-only
"""Delete one name of a file that has others. Git shares its read-only files between two copies of a repository by hard links, and the mark
"read-only" belongs to the file, not to the name: taking it away here would take it away in the repository of the owner, too."""
from __future__ import annotations

import ctypes
import os
import sys

_DELETE, _SHARE_ALL, _EXISTING = 0x10000, 7, 3
_THE_LINK_ITSELF = 0x00200000
_DISPOSITION_EX = 21  # FileDispositionInfoEx
_DELETE_NOW_ALSO_READ_ONLY = 0x1 | 0x2 | 0x10  # DELETE, POSIX_SEMANTICS, IGNORE_READONLY_ATTRIBUTE: Windows 10 1809 and later, NTFS


def has_other_names(path: str) -> bool:
    return os.lstat(path).st_nlink > 1


def delete_one_name(path: str) -> None:
    """Raises ``OSError`` when the system cannot do that; the file is as before then."""
    if sys.platform != "win32":
        os.unlink(path)
        return
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    kernel32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateFileW(path, _DELETE, _SHARE_ALL, None, _EXISTING, _THE_LINK_ITSELF, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        what = wintypes.DWORD(_DELETE_NOW_ALSO_READ_ONLY)
        if not kernel32.SetFileInformationByHandle(handle, _DISPOSITION_EX, ctypes.byref(what), ctypes.sizeof(what)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)
