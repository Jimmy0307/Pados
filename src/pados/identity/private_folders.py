# SPDX-License-Identifier: AGPL-3.0-only
"""Private folders of PADOS outside the identity store: backups, staging, ledgers, credentials.

On Windows ``mkdir(mode=0o700)`` of Python 3.12.4 and later makes a folder with a protected access list for SYSTEM, the
administrators and the *owner*. What an elevated program makes is owned by the group of administrators, so the same person
without elevated rights cannot open such a folder, and neither can PostgreSQL's ``initdb``, which gives up that group first.

Here the account itself has a right, by the SID of the process token, beside SYSTEM and the administrators; everything made
inside inherits it and nobody else has access. The identity store and the first key of the database stay narrower
(``fs_security.make_private_directory``: no administrators). On other systems the folder has the mode 0700."""
from __future__ import annotations

import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from pados.identity.fs_security import protected_sddl
from pados.identity.long_paths import below, deep, given, is_link

# What Python writes for mode 0o700. Only a folder with exactly this list, owned by the administrators, is repaired. When the owner is set
# later, Windows switches the entry of the owner off (IO: only for what is made inside); the account has no right then either.
_SYSTEM_AND_ADMINISTRATORS = frozenset({"(A;OICI;FA;;;SY)", "(A;OICI;FA;;;BA)"})
_OF_ADMINISTRATORS = frozenset(_SYSTEM_AND_ADMINISTRATORS | {f"(A;{flags};FA;;;OW)"} for flags in ("OICI", "IO", "OICIIO"))
_DEPTH = 4
_NOT_SEARCHED = frozenset({"runtime", "models"})  # large, and never made with a private list of their own


# What the person can do. The page, `pados`, the doctor and the guides say the same: a start gives the account its right (below).
REPAIR = ("To repair this, start PADOS once as administrator: right-click PADOS in the Start menu and choose “Run as administrator”, "
          "or run “pados up” in a terminal that you opened as administrator. Then restart Windows and start PADOS normally.")
REPAIR_ZH = ("修復方法：以系統管理員身分啟動 PADOS 一次。在開始功能表的 PADOS 上按右鍵，選擇「以系統管理員身分執行」，或在以系統管理員身分開啟的終端機"
             "執行「pados up」。接著重新啟動 Windows，再以一般方式啟動 PADOS。")


class FolderOfAdministrators(PermissionError):
    """An earlier run with administrator rights made this folder; the account alone cannot use it."""

    code = "FOLDER_OF_ADMINISTRATORS"


def folder_sddl(user_sid: str) -> str:
    return f"{protected_sddl(user_sid)}(A;OICI;FA;;;BA)"


def _is_of_administrators(sddl: str) -> bool:
    match = re.fullmatch(r"O:(BA|S-1-5-32-544)(?:G:.+?)?D:P(?:AI)?((?:\([^()]*\))+)", sddl)
    return match is not None and frozenset(re.findall(r"\([^()]*\)", match.group(2))) in _OF_ADMINISTRATORS


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    from pados.identity import fs_security

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _OWNER, _DACL, _PROTECTED_DACL, _FILE_OBJECT = 0x1, 0x4, 0x80000000, 1

    class _Attributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", wintypes.LPVOID), ("bInheritHandle", wintypes.BOOL)]

    _pointer = ctypes.POINTER(wintypes.LPVOID)
    _kernel32.LocalFree.argtypes = [wintypes.LPVOID]
    _kernel32.LocalFree.restype = wintypes.LPVOID
    _kernel32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_Attributes)]
    _kernel32.CreateDirectoryW.restype = wintypes.BOOL
    _WRITE_DAC, _SHARE_ALL, _EXISTING, _FOLDER_TOO, _THE_LINK_ITSELF = 0x40000, 7, 3, 0x02000000, 0x00200000
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, _pointer, wintypes.LPVOID]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, _pointer, wintypes.LPVOID]
    _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.GetSecurityDescriptorDacl.argtypes = [
        wintypes.LPVOID, ctypes.POINTER(wintypes.BOOL), _pointer, ctypes.POINTER(wintypes.BOOL)]
    _advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    _advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, _pointer, _pointer, _pointer,
                                                _pointer, _pointer]
    _advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    _advapi32.SetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID,
                                                wintypes.LPVOID, wintypes.LPVOID]
    _advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

    @contextmanager
    def _own_descriptor() -> Iterator[wintypes.LPVOID]:
        descriptor = wintypes.LPVOID()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                folder_sddl(fs_security.current_user_sid()), 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield descriptor
        finally:
            _kernel32.LocalFree(descriptor)

    def _create(path: Path) -> None:
        with _own_descriptor() as descriptor:
            attributes = _Attributes(ctypes.sizeof(_Attributes), descriptor, False)
            if not _kernel32.CreateDirectoryW(str(path), ctypes.byref(attributes)):
                raise ctypes.WinError(ctypes.get_last_error())  # FileExistsError, FileNotFoundError, PermissionError, ...

    def access_list(path: Path) -> str:
        """Owner and access list as text (SDDL)."""
        descriptor, text = wintypes.LPVOID(), wintypes.LPVOID()
        error = _advapi32.GetNamedSecurityInfoW(deep(path), _FILE_OBJECT, _OWNER | _DACL, None, None, None, None,
                                                ctypes.byref(descriptor))
        if error:
            raise ctypes.WinError(error)
        try:
            if not _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, _OWNER | _DACL,
                                                                                 ctypes.byref(text), None):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                return ctypes.wstring_at(text.value or 0)
            finally:
                _kernel32.LocalFree(text)
        finally:
            _kernel32.LocalFree(descriptor)

    def _give_to_account(path: Path) -> None:
        """Replace the list by ours. Windows hands it on to everything inside that inherits."""
        present, dacl, defaulted = wintypes.BOOL(), wintypes.LPVOID(), wintypes.BOOL()
        with _own_descriptor() as descriptor:
            if not _advapi32.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl),
                                                       ctypes.byref(defaulted)) or not dacl.value:
                raise ctypes.WinError(ctypes.get_last_error())
            error = _advapi32.SetNamedSecurityInfoW(deep(path), _FILE_OBJECT, _DACL | _PROTECTED_DACL, None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)

    def take_for_account(path: Path) -> None:
        """A folder that was copied has the list of the place where it lies now, often with a right for every account. It gets ours, and
        with it everything inside that inherits. ``PermissionError``: it belongs to another account."""
        path = given(path)
        if fs_security.windows_problem(path) is not None:
            _give_to_account(path)
            if (reason := fs_security.windows_problem(path)) is not None:
                raise PermissionError(f"{path}: {reason}")

    _UNPROTECTED_DACL = 0x20000000

    class _EmptyList(ctypes.Structure):  # an ACL without entries: only what is inherited counts
        _fields_ = [("AclRevision", ctypes.c_ubyte), ("Sbz1", ctypes.c_ubyte), ("AclSize", ctypes.c_ushort),
                    ("AceCount", ctypes.c_ushort), ("Sbz2", ctypes.c_ushort)]

    def _owner(path: Path) -> str:
        found = re.match(r"O:(S-1-[0-9-]+|[A-Z]{2})", access_list(path))
        return {"BA": "S-1-5-32-544", "SY": "S-1-5-18"}.get(found.group(1), found.group(1)) if found else ""

    def _has_our_owner(path: Path) -> bool:
        return _owner(path) in fs_security.acceptable_owners(fs_security.current_user_sid())

    def may_be_ours(path: Path) -> bool:
        """The owner of a file may always change its rights, so another account as owner is as good as another account with rights."""
        try:
            return _has_our_owner(given(path))
        except OSError:  # not even that can be read
            return False

    def _has_own_rights(path: Path) -> bool:
        return re.search(r"D:(?!AI)|\((?:A|D);(?![^;]*ID)", access_list(path)) is not None

    def _may_change_rights(path: Path) -> bool:
        handle = _kernel32.CreateFileW(deep(path), _WRITE_DAC, _SHARE_ALL, None, _EXISTING, _FOLDER_TOO | _THE_LINK_ITSELF, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            return False
        _kernel32.CloseHandle(handle)
        return True

    def is_foreign(path: Path) -> bool:
        """Of another account, or with rights that only another account may change: ``inherit_below`` would fail there. ``PermissionError``:
        another account, too. Another ``OSError`` says nothing about the owner."""
        return not _has_our_owner(path) or (_has_own_rights(path) and not _may_change_rights(path))

    def inherit_below(home: Path, skip: Callable[[Path], bool]) -> None:
        """Rights that a file or folder inside has of its own are taken away: only those of ``home`` count. A link is left alone: what it
        leads to is not part of this folder. ``skip``: folders not to look into."""
        empty = _EmptyList(2, 0, ctypes.sizeof(_EmptyList), 0, 0)
        for path in (Path(entry.path) for _, entry in below(home, skip) if not is_link(entry)):
            if _has_own_rights(path):
                error = _advapi32.SetNamedSecurityInfoW(deep(path), _FILE_OBJECT, _DACL | _UNPROTECTED_DACL, None, None,
                                                        ctypes.cast(ctypes.byref(empty), wintypes.LPVOID), None)
                if error:
                    raise ctypes.WinError(error)

    def is_of_administrators(path: Path) -> bool:
        try:
            return _is_of_administrators(access_list(path))
        except OSError:
            return False

    def _settle(path: Path) -> None:
        """An existing folder: repaired when an elevated run made it, left alone otherwise, refused when it cannot be opened."""
        try:
            if _is_of_administrators(access_list(path)):
                _give_to_account(path)
            with os.scandir(deep(path)):
                pass
        except PermissionError as error:
            raise FolderOfAdministrators(error.errno, FolderOfAdministrators.code, str(path)) from None
else:
    def _create(path: Path) -> None:
        os.mkdir(path, 0o700)

    def _give_to_account(path: Path) -> None:
        return None

    def take_for_account(path: Path) -> None:
        return None

    def may_be_ours(path: Path) -> bool:
        return True

    def is_foreign(path: Path) -> bool:
        return False

    def inherit_below(home: Path, skip: Callable[[Path], bool]) -> None:
        return None

    def is_of_administrators(path: Path) -> bool:
        return False

    def _settle(path: Path) -> None:
        return None


def make_private_folder(path: Path, *, parents: bool = False, exist_ok: bool = False) -> None:
    """``Path.mkdir(mode=0o700)`` with a right of the account itself. Folders above are made as usual."""
    if parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _create(path)
    except FileExistsError:
        if not exist_ok or not path.is_dir():
            raise
        _settle(given(path))


@contextmanager
def private_temporary_folder(prefix: str, parent: Path) -> Iterator[Path]:
    """Like ``TemporaryDirectory``, for content that is moved out and stays: it keeps the list that it got here."""
    with tempfile.TemporaryDirectory(prefix=prefix, dir=parent) as name:
        _give_to_account(given(Path(name)))
        yield Path(name)


def new_private_folder(prefix: str, parent: Path) -> Path:
    """Like ``mkdtemp``."""
    path = parent / f"{prefix}{secrets.token_hex(4)}"
    make_private_folder(path)
    return path


def make_folder_as_private_as_possible(path: Path) -> None:
    """For a place outside PADOS that may know no rights, such as a USB stick or a network share: some take a folder with our list and
    ignore it, some refuse it. Then an ordinary folder is made, and ``others_may_read`` says so."""
    try:
        make_private_folder(path)
    except FileExistsError:
        raise
    except OSError as error:
        try:
            path.mkdir()
        except OSError:
            raise error from None  # the first reason: a full disk, or no right to write there


def others_may_read(path: Path) -> bool:
    """Whether the folder lacks the protection that ``make_private_folder`` gives. TRUE when nobody can say."""
    if sys.platform == "win32":
        try:
            return "D:P" not in access_list(path)  # without it, or without any list, the rights of the place count
        except OSError:
            return True
    return bool(path.stat().st_mode & 0o077)


def closed_folders(home: Path, *, repair: bool) -> list[Path]:
    """The private folders in the data folder that this account cannot open. ``repair``: first give it a right where it may.

    Program copies and models are left out, and so is what lies more than a few folders deep: PADOS makes its private
    folders near the top. Links are not followed."""
    if sys.platform != "win32":
        return []
    closed: list[Path] = []
    waiting = [(home, deep(given(home)), 0)]
    while waiting:
        folder, place, depth = waiting.pop()
        try:
            if repair:
                _settle(Path(place))
            with os.scandir(place) as entries:
                inside = [(folder / entry.name, entry.path) for entry in entries if entry.is_dir(follow_symlinks=False) and not entry.is_junction()]
        except PermissionError:
            closed.append(folder)
            continue
        except OSError:  # it went away meanwhile, or it is no ordinary folder
            continue
        if depth < _DEPTH:
            waiting += [(path, place, depth + 1) for path, place in inside if depth or path.name.casefold() not in _NOT_SEARCHED]
    return sorted(closed)


__all__ = ["REPAIR", "REPAIR_ZH", "FolderOfAdministrators", "closed_folders", "folder_sddl", "inherit_below", "is_foreign",
           "is_of_administrators", "make_private_folder", "may_be_ours", "new_private_folder", "private_temporary_folder",
           "take_for_account"]
