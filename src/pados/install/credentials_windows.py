# SPDX-License-Identifier: AGPL-3.0-only
"""The Windows Credential Manager through ``advapi32`` (generic credentials of this account on this computer).

An entry is called ``PADOS/<installation>/<name>``; the owner sees and can delete it under "Windows Credentials"."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any

from pados.install.credentials import CredentialError, checked_name, checked_value

if sys.platform != "win32":  # pragma: no cover - a guard for type checkers and for a wrong import
    raise ImportError("the Windows Credential Manager exists on Windows only")

_GENERIC = 1
_PERSIST_LOCAL_MACHINE = 2  # this computer only: never copied to a domain profile
_NOT_FOUND = 1168
_NO_LOGON_SESSION = 1312


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR)]


_Pointer = ctypes.POINTER(_Credential)


def _library() -> Any:
    library = ctypes.WinDLL("advapi32", use_last_error=True)
    library.CredWriteW.argtypes = [_Pointer, wintypes.DWORD]
    library.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Pointer)]
    library.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    library.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                       ctypes.POINTER(ctypes.POINTER(_Pointer))]
    library.CredFree.argtypes = [ctypes.c_void_p]
    library.CredFree.restype = None
    return library


def _failure(otherwise: str) -> CredentialError:
    return CredentialError("CREDENTIAL_STORE_UNAVAILABLE" if ctypes.get_last_error() == _NO_LOGON_SESSION else otherwise)


class WindowsCredentialStore:
    kind = "WINDOWS_CREDENTIAL_MANAGER"

    def __init__(self, installation: str) -> None:
        self._prefix = f"PADOS/{installation}/"
        self._api = _library()

    def get(self, name: str) -> str | None:
        found = _Pointer()
        if not self._api.CredReadW(self._prefix + checked_name(name), _GENERIC, 0, ctypes.byref(found)):
            if ctypes.get_last_error() == _NOT_FOUND:
                return None
            raise _failure("CREDENTIAL_NOT_READABLE")
        try:
            item = found.contents
            return ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("utf-8")
        except UnicodeDecodeError:
            raise CredentialError("CREDENTIAL_NOT_READABLE") from None
        finally:
            self._api.CredFree(found)

    def set(self, name: str, value: str) -> None:
        raw = checked_value(value)
        blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        item = _Credential(Type=_GENERIC, TargetName=self._prefix + checked_name(name), Comment="Written by PADOS",
                           CredentialBlobSize=len(raw), CredentialBlob=blob, Persist=_PERSIST_LOCAL_MACHINE,
                           UserName="PADOS")
        if not self._api.CredWriteW(ctypes.byref(item), 0):
            raise _failure("CREDENTIAL_NOT_WRITTEN")

    def remove(self, name: str) -> bool:
        if self._api.CredDeleteW(self._prefix + checked_name(name), _GENERIC, 0):
            return True
        if ctypes.get_last_error() == _NOT_FOUND:
            return False
        raise _failure("CREDENTIAL_NOT_REMOVED")

    def names(self) -> tuple[str, ...]:
        count, rows = wintypes.DWORD(), ctypes.POINTER(_Pointer)()
        if not self._api.CredEnumerateW(self._prefix + "*", 0, ctypes.byref(count), ctypes.byref(rows)):
            if ctypes.get_last_error() == _NOT_FOUND:
                return ()
            raise _failure("CREDENTIAL_NOT_READABLE")
        try:
            targets = [str(rows[index].contents.TargetName) for index in range(count.value)]
        finally:
            self._api.CredFree(rows)
        return tuple(sorted(target.removeprefix(self._prefix) for target in targets))
