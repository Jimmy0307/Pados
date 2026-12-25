# SPDX-License-Identifier: AGPL-3.0-only
"""The running programs. Not ``psutil.process_iter(["exe"])``: it puts its answer on objects that all threads share, so the guard, which
looks all the time, took away what a test had just asked for."""
from __future__ import annotations

import contextlib
import ctypes
from collections.abc import Iterator
from ctypes import wintypes

import psutil


def long_path(path: str) -> str:
    """PostgreSQL is started by the short name of a folder that the code page does not know, and is listed with it."""
    if "~" not in path:
        return path
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.WinDLL("kernel32").GetLongPathNameW(path, buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else path


def running() -> Iterator[tuple[psutil.Process, str, str]]:
    """(process, name, path); a program that ended meanwhile, or that this account may not ask, is left out."""
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error, OSError):
            yield process, process.name(), long_path(process.exe() or "")


def names_below(*folders: str) -> list[str]:
    places = tuple(folder.casefold() for folder in folders)
    return sorted(name for _, name, path in running() if path.casefold().startswith(places))


class _Entry(ctypes.Structure):
    _fields_ = (("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t), ("module", wintypes.DWORD),
                ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260))


def right_now() -> list[tuple[int, int, str, str | None]]:
    """(process, its parent, name, path) in some hundredths of a second: for programs that are about to end. The path is None when the program ended
    before it could be asked, and "" when this account may not ask."""
    kernel32, entry, found = ctypes.WinDLL("kernel32"), _Entry(), []
    kernel32.CreateToolhelp32Snapshot.restype = kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.Process32FirstW.argtypes = kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Entry)]
    everything = kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    entry.size = ctypes.sizeof(_Entry)
    more = kernel32.Process32FirstW(everything, ctypes.byref(entry))
    while more:
        found.append((int(entry.pid), int(entry.parent), str(entry.name)))
        more = kernel32.Process32NextW(everything, ctypes.byref(entry))
    kernel32.CloseHandle(everything)
    # The newest first, as Windows lists them last: they are the ones that can end meanwhile.
    return [(pid, parent, name, _path_of(pid)) for pid, parent, name in reversed(found)]


def _path_of(pid: int) -> str | None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None if ctypes.get_last_error() == 87 else ""  # ERROR_INVALID_PARAMETER: there is no such process any more
    buffer, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
    known = kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size))
    kernel32.CloseHandle(process)
    return long_path(buffer.value) if known else None
