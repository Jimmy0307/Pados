# SPDX-License-Identifier: AGPL-3.0-only
"""A program started from Git Bash as administrator can have the privileges of a backup program switched on, and then no rule of a file stops
it. A test of a file that may not be deleted switches them off for itself and for the programs that it starts."""
from __future__ import annotations

import contextlib
import ctypes
import sys
from collections.abc import Iterator

if sys.platform == "win32":
    from ctypes import wintypes

    _TOKEN_ADJUST_PRIVILEGES, _TOKEN_QUERY = 0x20, 0x8
    _NAMES = ("SeRestorePrivilege", "SeBackupPrivilege")

    class _Privileges(ctypes.Structure):
        """TOKEN_PRIVILEGES with places for both."""

        _fields_ = [("count", wintypes.DWORD), ("entries", (wintypes.DWORD * 3) * len(_NAMES))]  # LUID (low, high), attributes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    _advapi32.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                                ctypes.c_void_p]

    def _adjust(token: wintypes.HANDLE, wanted: _Privileges) -> _Privileges:
        """Returns the ones that this call changed, as they were before."""
        before, size = _Privileges(), wintypes.DWORD()
        if not _advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), ctypes.sizeof(before), ctypes.byref(before),
                                               ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return before

    @contextlib.contextmanager
    def rights_count() -> Iterator[int]:
        """Gives how many privileges were switched off. An account that has none of them needs nothing."""
        token = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            off = _Privileges(count=len(_NAMES))
            for place, name in enumerate(_NAMES):
                if not _advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(off.entries[place])):
                    raise ctypes.WinError(ctypes.get_last_error())
            before = _adjust(token, off)
            try:
                yield int(before.count)
            finally:
                if before.count:
                    _adjust(token, before)
        finally:
            _kernel32.CloseHandle(token)
else:
    @contextlib.contextmanager
    def rights_count() -> Iterator[int]:
        yield 0


__all__ = ["rights_count"]
