# SPDX-License-Identifier: AGPL-3.0-only
"""Removing a folder on Windows while a program may still be changing it, and when it closed folders with an access list.

As in ``remove_linux.py`` nothing uses a path: every entry is opened below the open handle of its folder, as itself and not as what
it stands for, and is judged, read and deleted through its handle. A folder that became a junction meanwhile is still read as the
folder. Win32 can not open below a handle, so this calls ``NtCreateFile``.

A program can give a folder it made an access list that refuses everyone, this user included. The owner may always replace the
list, and the user is the owner. Only the list of a folder is ever replaced, never that of a file: a file can have a second name
somewhere else, and whoever has all rights to its folder may delete it. What stays: a folder that is not empty and has an entry
against its owner (OWNER RIGHTS). Only an administrator can open that.
"""
from __future__ import annotations

import ctypes
import os
import struct
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import cache
from typing import Any
from uuid import uuid4

from pados.execution.windows_job import _kernel32, _library

NEAR = 32
_DELETE, _WRITE_DAC, _SYNCHRONIZE = 0x10000, 0x40000, 0x100000
_LIST, _TRAVERSE, _DELETE_CHILD, _READ_ATTRIBUTES = 0x1, 0x20, 0x40, 0x80
_SHARE_ALL, _OPEN = 7, 1
_AS_ITSELF, _FOR_BACKUP, _WAITS = 0x200000, 0x4000, 0x20
_GONE = {0xC0000034, 0xC000003A}  # no such name, no such path. Not 0xC0000056: deleted, but still there while a program has it open
_DENIED = 0xC0000022
_KIND, _ENTRIES, _FIRST_ENTRIES, _DISPOSITION = 9, 14, 15, 21
_REMOVE_NOW = 0x1 | 0x2 | 0x10  # delete, the name goes at once, also when read-only
_RENAME = 10
_NO_MORE, _NOT_EMPTY = 18, 145
_IS_FOLDER, _IS_REPARSE, _STANDS_FOR_ANOTHER = 0x10, 0x400, 0x20000000  # the last is a bit of the reparse tag
_ONLY_THIS_LIST = 0x80000004  # the access list, and nothing inherited


class _Name(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint16), ("maximum", ctypes.c_uint16), ("text", ctypes.c_void_p)]


class _Object(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("below", ctypes.c_void_p), ("name", ctypes.c_void_p), ("flags", ctypes.c_uint32),
                ("security", ctypes.c_void_p), ("quality", ctypes.c_void_p)]


@cache
def _api() -> Any:
    lib = _kernel32()
    for name in ("GetFileInformationByHandleEx", "SetFileInformationByHandle"):
        function = getattr(lib, name)
        function.restype, function.argtypes = ctypes.c_int, [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    return lib


@cache
def _nt() -> Any:
    lib = _library("ntdll")
    lib.NtCreateFile.restype = lib.NtSetInformationFile.restype = ctypes.c_uint32
    lib.NtCreateFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, *[ctypes.c_void_p] * 3, *[ctypes.c_uint32] * 4, ctypes.c_void_p,
                                 ctypes.c_uint32]
    lib.NtSetInformationFile.argtypes = [*[ctypes.c_void_p] * 3, ctypes.c_uint32, ctypes.c_uint32]
    return lib


def _error() -> OSError:
    code = int(getattr(ctypes, "get_last_error")())  # noqa: B009 - only there on Windows
    return PermissionError(code, "WINDOWS") if code == 5 else OSError(code, "WINDOWS")


def _check(status: int) -> None:
    if status in _GONE:
        raise FileNotFoundError(f"NT_{status:08X}")
    if status == _DENIED:
        raise PermissionError(f"NT_{status:08X}")
    if status:
        raise OSError(f"NT_{status:08X}")


def _open(name: bytes, below: int | None, access: int, *, as_itself: bool = True) -> int:
    """``name`` in UTF-16. An empty one opens the entry of ``below`` again, with other rights. ``as_itself``: a link is opened, not
    followed."""
    text = ctypes.create_string_buffer(name, len(name) or 2)
    given = _Name(len(name), len(name), ctypes.addressof(text))
    wanted = _Object(ctypes.sizeof(_Object), below, ctypes.addressof(given), 0, None, None)
    found, state = ctypes.c_void_p(), (ctypes.c_void_p * 2)()
    options = (_AS_ITSELF if as_itself else 0) | _FOR_BACKUP | (_WAITS if access & _SYNCHRONIZE else 0)
    status = _nt().NtCreateFile(ctypes.byref(found), access, ctypes.byref(wanted), ctypes.byref(state), None, 0, _SHARE_ALL, _OPEN, options, None, 0)
    _check(status)
    return int(found.value or 0)


@contextmanager
def _handle(name: bytes, below: int | None, access: int, *, as_itself: bool = True) -> Iterator[int]:
    found = _open(name, below, access, as_itself=as_itself)
    try:
        yield found
    finally:
        _api().CloseHandle(found)


def _is_folder(handle: int) -> bool:
    """A real folder: neither a link nor a junction. A folder kept by a cloud drive has a tag too, and is one."""
    kind = (ctypes.c_uint32 * 2)()
    if not _api().GetFileInformationByHandleEx(handle, _KIND, ctypes.byref(kind), ctypes.sizeof(kind)):
        raise _error()
    return bool(kind[0] & _IS_FOLDER and not (kind[0] & _IS_REPARSE and kind[1] & _STANDS_FOR_ANOTHER))


def _unlock(handle: int) -> None:
    """Replaces the access list of this one folder: all rights for this user, and nobody else."""
    from pados.identity.windows_account import token_account

    security, made = _library("advapi32"), ctypes.c_void_p()
    convert, put = security.ConvertStringSecurityDescriptorToSecurityDescriptorW, security.SetKernelObjectSecurity
    convert.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    put.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    if not convert(f"D:P(A;;FA;;;{token_account().sid})", 1, ctypes.byref(made), None):
        raise _error()
    free = _api().LocalFree
    free.restype, free.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    try:
        with _handle(b"", handle, _WRITE_DAC) as owned:
            if not put(owned, _ONLY_THIS_LIST, made):
                raise _error()
    finally:
        free(made)


def _delete(handle: int) -> None:
    how = ctypes.c_uint32(_REMOVE_NOW)
    if not _api().SetFileInformationByHandle(handle, _DISPOSITION, ctypes.byref(how), ctypes.sizeof(how)):
        raise _error()


def _move(handle: int, top: int) -> None:
    """Gives the open entry a new name in the open folder ``top``. It never replaces anything."""
    name = uuid4().hex.encode("utf-16-le")
    wanted = ctypes.create_string_buffer(struct.pack("@IxxxxPI", 0, top, len(name)) + name)
    state = (ctypes.c_void_p * 2)()
    _check(_nt().NtSetInformationFile(handle, ctypes.byref(state), wanted, len(wanted), _RENAME))


@contextmanager
def _entered(handle: int) -> Iterator[int]:
    """The same folder, open for reading and for deleting what is in it, also when it was closed with an access list."""
    wanted = _LIST | _TRAVERSE | _DELETE_CHILD | _SYNCHRONIZE
    try:
        reader = _open(b"", handle, wanted)
    except PermissionError:
        _unlock(handle)
        reader = _open(b"", handle, wanted)
    try:
        yield reader
    finally:
        _api().CloseHandle(reader)


class _Removal:
    """A folder ``NEAR`` levels down moves up into ``top`` before it is emptied: Windows needs longer for each entry the deeper it
    lies, but a move takes long too. Names are read in parts and removed at once, so a try that runs out of time still leaves less
    than it found."""

    def __init__(self, top: int, until: float) -> None:
        self.top, self.until = top, until
        self.problem: OSError | None = None

    def _in_time(self) -> None:
        if time.monotonic() > self.until:
            raise TimeoutError("REMOVAL_TOOK_TOO_LONG")

    def _names(self, reader: int, stuck: set[bytes]) -> list[bytes]:
        """The next names that are not ``stuck``, or none when there are no others."""
        found, buffer, kind = list[bytes](), ctypes.create_string_buffer(64 * 1024), _FIRST_ENTRIES
        while not found:
            self._in_time()
            if not _api().GetFileInformationByHandleEx(reader, kind, buffer, len(buffer)):
                if (failed := _error()).errno != _NO_MORE:
                    raise failed
                break
            kind, place, step, page = _ENTRIES, 0, -1, buffer.raw
            while step:
                step, = struct.unpack_from("<I", page, place)
                length, = struct.unpack_from("<I", page, place + 60)
                name = page[place + 68:place + 68 + length]
                if name not in (b".\0", b".\0.\0") and name not in stuck:
                    found.append(name)
                place += step
        return found

    def _each(self, reader: int, work: Callable[[bytes], None]) -> None:
        stuck = set[bytes]()
        while names := self._names(reader, stuck):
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

    def _remove(self, name: bytes, below: int, depth: int) -> None:
        with _handle(name, below, _DELETE | _READ_ATTRIBUTES) as handle:
            try:
                _delete(handle)  # a file, a link or an empty folder
                return
            except OSError as exc:
                if exc.errno != _NOT_EMPTY:
                    raise
            if depth == NEAR:
                _move(handle, self.top)
                return
            refused: OSError | None = None
            if _is_folder(handle):
                try:
                    with _entered(handle) as here:
                        self._each(here, lambda inner: self._remove(inner, here, depth + 1))
                except PermissionError as exc:  # closed even for its owner
                    refused = exc
            try:
                _delete(handle)
            except OSError as exc:
                raise refused or exc from None

    def run(self) -> None:
        self._each(self.top, lambda name: self._remove(name, self.top, 0))
        if self.problem is not None:
            raise self.problem


def remove(path: str, until: float) -> None:
    """Removes ``path``, an entry of a folder that no other program writes to. That folder may itself be reached through a link."""
    parent = os.path.dirname(path).removeprefix("\\\\?\\")
    place = f"\\??\\UNC{parent[1:]}" if parent.startswith("\\\\") else f"\\??\\{parent}"
    try:
        with (_handle(place.encode("utf-16-le", "surrogatepass"), None, _TRAVERSE | _READ_ATTRIBUTES, as_itself=False) as above,
              _handle(os.path.basename(path).encode("utf-16-le", "surrogatepass"), above, _DELETE | _READ_ATTRIBUTES) as handle):
            if _is_folder(handle):
                with _entered(handle) as top:
                    _Removal(top, until).run()
            _delete(handle)
    except FileNotFoundError:
        return
