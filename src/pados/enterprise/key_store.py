# SPDX-License-Identifier: AGPL-3.0-only
"""Provider keys in the key store of the operating system, as an option beside environment variables.

A provider names its key (``ACME_API_KEY``). At a call, an environment variable with that name is used first; without one,
the key saved here under the same name. Only ``pados provider-key`` writes, for a person at the terminal. A value is read
inside one call and is never shown, logged, written to a file or put into a backup or an export.

* Windows: the Credential Manager of the signed-in account (DPAPI protects it at rest). It stays on this computer.
* Other systems: refused. The Secret Service of Linux would need a D-Bus library that PADOS does not carry.
"""
from __future__ import annotations

import ctypes
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pados.enterprise.secrets import EnvironmentSecretResolver, SecretValue, reserved_env_name

PREFIX = "PADOS/provider-key/"
KEY_MAX = 1200  # characters; the Credential Manager holds 2,560 bytes
_NAME = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
_ENV_REF = "secretref://env/"
_GENERIC, _THIS_COMPUTER, _NOT_FOUND = 1, 2, 1168


class KeyStoreError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StoredKey:
    name: str
    saved_at: datetime


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    def moment(self) -> datetime:
        ticks = (int(self.high) << 32) | int(self.low)  # 100 ns since 1601
        return datetime.fromtimestamp(ticks / 10_000_000 - 11_644_473_600, UTC)


class _Credential(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint32), ("type", ctypes.c_uint32), ("target", ctypes.c_wchar_p), ("comment", ctypes.c_wchar_p),
                ("written", _FileTime), ("size", ctypes.c_uint32), ("blob", ctypes.c_void_p), ("persist", ctypes.c_uint32),
                ("attribute_count", ctypes.c_uint32), ("attributes", ctypes.c_void_p), ("alias", ctypes.c_wchar_p),
                ("user", ctypes.c_wchar_p)]


def _api() -> Any:
    loader = getattr(ctypes, "WinDLL", None)
    if sys.platform != "win32" or loader is None:
        raise KeyStoreError("KEY_STORE_NOT_ON_THIS_SYSTEM")
    api = loader("advapi32", use_last_error=True)
    api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), ctypes.c_uint32]
    api.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(_Credential))]
    api.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    api.CredEnumerateW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                   ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(_Credential)))]
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def _failed() -> KeyStoreError | None:
    """The refusal for the last error, or None when the entry simply does not exist."""
    get_last_error = getattr(ctypes, "get_last_error", lambda: 0)
    return None if get_last_error() == _NOT_FOUND else KeyStoreError("KEY_STORE_NOT_AVAILABLE")


def checked_name(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise KeyStoreError("PROVIDER_AUTH_ENV_NAME_INVALID")
    if reserved_env_name(name):
        raise KeyStoreError("PROVIDER_AUTH_ENV_RESERVED")
    return name


def checked_key(value: str) -> str:
    if not value or len(value) > KEY_MAX or not value.isascii() or any(not 32 < ord(ch) < 127 for ch in value):
        raise KeyStoreError("PROVIDER_KEY_INVALID")  # a space or a line break is always a copying mistake
    return value


@dataclass(frozen=True)
class KeyStore:
    prefix: str = field(default=PREFIX)

    def save(self, name: str, value: SecretValue) -> None:
        """Save or replace. The old value is gone afterwards."""
        api, data = _api(), checked_key(value.reveal()).encode("ascii")
        buffer = ctypes.create_string_buffer(data, len(data))
        entry = _Credential(type=_GENERIC, target=self.prefix + checked_name(name), comment="Key of an AI provider, saved by PADOS",
                            size=len(data), blob=ctypes.cast(buffer, ctypes.c_void_p), persist=_THIS_COMPUTER, user="PADOS")
        try:
            if not api.CredWriteW(ctypes.byref(entry), 0):
                raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")
        finally:
            ctypes.memset(buffer, 0, len(data))

    def read(self, name: str) -> SecretValue | None:
        api, found = _api(), ctypes.POINTER(_Credential)()
        if not api.CredReadW(self.prefix + checked_name(name), _GENERIC, 0, ctypes.byref(found)):
            if (problem := _failed()) is not None:
                raise problem
            return None
        try:
            return SecretValue(ctypes.string_at(found.contents.blob, found.contents.size).decode("ascii"))
        except UnicodeDecodeError:  # somebody else wrote the entry
            raise KeyStoreError("PROVIDER_KEY_INVALID") from None
        finally:
            api.CredFree(found)

    def delete(self, name: str) -> bool:
        if _api().CredDeleteW(self.prefix + checked_name(name), _GENERIC, 0):
            return True
        if (problem := _failed()) is not None:
            raise problem
        return False

    def names(self) -> tuple[StoredKey, ...]:
        """Names and times only; a value never leaves this module this way."""
        api, count, found = _api(), ctypes.c_uint32(), ctypes.POINTER(ctypes.POINTER(_Credential))()
        if not api.CredEnumerateW(self.prefix + "*", 0, ctypes.byref(count), ctypes.byref(found)):
            if (problem := _failed()) is not None:
                raise problem
            return ()
        try:
            entries = [found[index].contents for index in range(count.value)]
            return tuple(sorted((StoredKey(str(item.target).removeprefix(self.prefix), item.written.moment()) for item in entries),
                                key=lambda item: item.name))
        finally:
            api.CredFree(found)


class ProviderKeyResolver:
    """The key a provider names: its environment variable, else the entry with the same name in the key store."""

    def __init__(self, environ: Mapping[str, str] | None = None, store: KeyStore | None = None) -> None:
        self._environment, self._store = EnvironmentSecretResolver(environ), store or KeyStore()

    def resolve(self, ref: str) -> SecretValue | None:
        found = self._environment.resolve(ref)
        if found is not None or not ref.startswith(_ENV_REF):
            return found
        try:
            return self._store.read(ref.removeprefix(_ENV_REF))
        except KeyStoreError:  # as a variable that is not set: the call is refused with the name of the key
            return None


def key_present(name: str, environ: Mapping[str, str] | None = None) -> bool:
    return ProviderKeyResolver(environ).resolve(f"{_ENV_REF}{name}") is not None
