# SPDX-License-Identifier: AGPL-3.0-only
"""Provider keys in the key store of the operating system, as an option beside environment variables.

A provider names its key (``ACME_API_KEY``). At a call, an environment variable with that name is used first; without one,
the key saved here under the same name, and only for the address it was saved for: a contract that names the same key but
another host does not get it. Only ``pados provider-key`` writes, for a person at the terminal. A value is read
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
from urllib.parse import urlsplit

from pados.enterprise.secrets import EnvironmentSecretResolver, SecretValue, reserved_env_name
from pados.logging_config import get_logger

_LOG = get_logger("pados.enterprise.key_store")
PREFIX = "PADOS/provider-key/"
KEY_MAX = 1200  # characters; the Credential Manager holds 2,560 bytes
_NAME = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
_ENV_REF = "secretref://env/"
_PORTS = {"https": 443, "http": 80}
_GENERIC, _THIS_COMPUTER, _NOT_FOUND = 1, 2, 1168


class KeyStoreError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StoredKey:
    name: str
    saved_at: datetime
    address: str  # the only one this key is given to, such as https://api.example.com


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


def address_of(url: str) -> str:
    """Scheme, host and port of an address: what a saved key is bound to."""
    try:
        parts = urlsplit(url.strip())
        host, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        raise KeyStoreError("PROVIDER_KEY_ADDRESS_INVALID") from None
    if parts.scheme not in _PORTS or not host or parts.username is not None or not host.isascii() or len(host) > 253:
        raise KeyStoreError("PROVIDER_KEY_ADDRESS_INVALID")
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown}" + (f":{port}" if port and port != _PORTS[parts.scheme] else "")


def checked_key(value: str) -> str:
    if not value or len(value) > KEY_MAX or not value.isascii() or any(not 32 < ord(ch) < 127 for ch in value):
        raise KeyStoreError("PROVIDER_KEY_INVALID")  # a space or a line break is always a copying mistake
    return value


@dataclass(frozen=True)
class KeyStore:
    prefix: str = field(default=PREFIX)

    def save(self, name: str, value: SecretValue, address: str) -> None:
        """Save or replace. The old value is gone afterwards."""
        api, data = _api(), checked_key(value.reveal()).encode("ascii")
        buffer = ctypes.create_string_buffer(data, len(data))
        entry = _Credential(type=_GENERIC, target=self.prefix + checked_name(name), comment="Key of an AI provider, saved by PADOS",
                            size=len(data), blob=ctypes.cast(buffer, ctypes.c_void_p), persist=_THIS_COMPUTER, user=address_of(address))
        try:
            if not api.CredWriteW(ctypes.byref(entry), 0):
                raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")
        finally:
            ctypes.memset(buffer, 0, len(data))

    def read(self, name: str, address: str) -> SecretValue | None:
        """The key, if one is saved. Refused for every address but the one it was saved for."""
        wanted = address_of(address)
        api, found = _api(), ctypes.POINTER(_Credential)()
        if not api.CredReadW(self.prefix + checked_name(name), _GENERIC, 0, ctypes.byref(found)):
            if (problem := _failed()) is not None:
                raise problem
            return None
        try:
            if found.contents.user != wanted:
                raise KeyStoreError("PROVIDER_KEY_FOR_ANOTHER_ADDRESS")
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
            return tuple(sorted((StoredKey(str(item.target).removeprefix(self.prefix), item.written.moment(), str(item.user or "")) for item in entries),
                                key=lambda item: item.name))
        finally:
            api.CredFree(found)


class ProviderKeyResolver:
    """The key a provider names: its environment variable, else the entry with the same name in the key store.

    ``address`` is where the key would be sent; a saved key is given out only for the address it was saved for.
    """

    def __init__(self, address: str, environ: Mapping[str, str] | None = None, store: KeyStore | None = None) -> None:
        self._address, self._environment, self._store = address, EnvironmentSecretResolver(environ), store or KeyStore()

    def resolve(self, ref: str) -> SecretValue | None:
        found = self._environment.resolve(ref)
        if found is not None or not ref.startswith(_ENV_REF):
            return found
        try:
            return self._store.read(ref.removeprefix(_ENV_REF), self._address)
        except KeyStoreError as exc:  # as a variable that is not set: the call is refused with the name of the key
            if exc.code == "PROVIDER_KEY_FOR_ANOTHER_ADDRESS":
                _LOG.warning("provider_key.refused", code=exc.code)
            return None


def key_present(name: str, address: str, environ: Mapping[str, str] | None = None) -> bool:
    return ProviderKeyResolver(address, environ).resolve(f"{_ENV_REF}{name}") is not None
