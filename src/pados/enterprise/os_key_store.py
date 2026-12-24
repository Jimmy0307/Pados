# SPDX-License-Identifier: AGPL-3.0-only
"""The key store of the operating system, and the only code of PADOS that talks to it.

``pados.enterprise.key_store`` says what is kept here; nothing else may use this module.

* Windows: the Credential Manager of the signed-in account (DPAPI). An entry stays on this computer.
* Linux: the Secret Service of the desktop session, through ``secret-tool`` of libsecret. A server without a session bus
  or without ``secret-tool`` has none: every action is refused there. PADOS never writes a secret into a plain file instead.
* Other systems: refused.

An entry has a scope (one PADOS installation), a name, a value, and the only address the value may be sent to. A value is
never part of an error, a ``repr``, a log or a command line, and no child process gets one in its environment.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pados.identity.private_folders import make_private_folder
from pados.lifecycle.atomic_replace import replace_with_retry
from pados.lifecycle.fswalk import FsPolicyError
from pados.lifecycle.locking import exclusive_lock
from pados.operability.host_program import find_program

VALUE_MAX = 2560  # bytes; what one entry of the Credential Manager holds
_GENERIC, _THIS_COMPUTER, _NOT_FOUND = 1, 2, 1168
_READ_SECONDS, _WRITE_SECONDS = 10, 60  # a locked store asks the person at the desktop to open it


class KeyStoreError(ValueError):
    """``code`` is a closed word; it never holds a value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StoredKey:
    name: str
    saved_at: datetime
    address: str  # the only one this key is given to, such as https://api.example.com


class Backend(Protocol):
    @property
    def kind(self) -> str: ...
    def save(self, name: str, value: bytes, address: str) -> None: ...
    def read(self, name: str, address: str) -> bytes | None: ...
    def delete(self, name: str) -> bool: ...
    def entries(self) -> tuple[StoredKey, ...]: ...
    def clear(self) -> int: ...


# --- Windows ----------------------------------------------------------------------------------------------------------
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


def _refuse_unless_missing() -> None:
    """Refuses with the last error of Windows, except when the entry simply does not exist."""
    if getattr(ctypes, "get_last_error", lambda: 0)() != _NOT_FOUND:
        raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")


class CredentialManager:
    """Entries are called ``<prefix><name>``; the owner sees and can delete them under "Windows Credentials"."""

    kind = "WINDOWS_CREDENTIAL_MANAGER"

    def __init__(self, prefix: str) -> None:
        self._prefix, self._api = prefix, _api()

    def save(self, name: str, value: bytes, address: str) -> None:
        buffer = ctypes.create_string_buffer(value, len(value))
        entry = _Credential(type=_GENERIC, target=self._prefix + name, comment="Saved by PADOS", size=len(value),
                            blob=ctypes.cast(buffer, ctypes.c_void_p), persist=_THIS_COMPUTER, user=address)
        try:
            if not self._api.CredWriteW(ctypes.byref(entry), 0):
                raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")
        finally:
            ctypes.memset(buffer, 0, len(value))

    def read(self, name: str, address: str) -> bytes | None:
        found = ctypes.POINTER(_Credential)()
        if not self._api.CredReadW(self._prefix + name, _GENERIC, 0, ctypes.byref(found)):
            _refuse_unless_missing()
            return None
        try:
            if found.contents.user != address:
                raise KeyStoreError("PROVIDER_KEY_FOR_ANOTHER_ADDRESS")
            return ctypes.string_at(found.contents.blob, found.contents.size)
        finally:
            self._api.CredFree(found)

    def delete(self, name: str) -> bool:
        if self._api.CredDeleteW(self._prefix + name, _GENERIC, 0):
            return True
        _refuse_unless_missing()
        return False

    def entries(self) -> tuple[StoredKey, ...]:
        count, found = ctypes.c_uint32(), ctypes.POINTER(ctypes.POINTER(_Credential))()
        if not self._api.CredEnumerateW(self._prefix + "*", 0, ctypes.byref(count), ctypes.byref(found)):
            _refuse_unless_missing()
            return ()
        try:
            items = [found[index].contents for index in range(count.value)]
            return tuple(StoredKey(str(item.target).removeprefix(self._prefix), item.written.moment(), str(item.user or ""))
                         for item in items)
        finally:
            self._api.CredFree(found)

    def clear(self) -> int:
        return sum(self.delete(item.name) for item in self.entries())


# --- Linux ------------------------------------------------------------------------------------------------------------
Run = Callable[[list[str], bytes | None, int], "tuple[int, bytes]"]
_CHILD_ENV = ("PATH", "HOME", "LANG", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY")


def _run(arguments: list[str], given: bytes | None, seconds: int) -> tuple[int, bytes]:
    """The value goes through a pipe. The child gets only the variables it needs, so none of the owner's keys."""
    done = None
    try:
        done = subprocess.run(arguments, input=given if given is not None else b"", stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=False, timeout=seconds,
                              env={name: os.environ[name] for name in _CHILD_ENV if name in os.environ})
    except (OSError, subprocess.TimeoutExpired):
        pass  # raised below, outside: the exception of a timeout holds the output, which can be the value
    if done is None:
        raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")
    return done.returncode, done.stdout


class SecretService:
    """``secret-tool`` can not list names without showing values, so names, addresses and times (only those) are kept in
    ``index``. The address is an attribute of the entry itself: a changed index gives no key to another address."""

    kind = "SECRET_SERVICE"

    def __init__(self, scope: str, index: Path, tool: str, run: Run = _run) -> None:
        self._scope, self._index, self._tool, self._call = scope, index, tool, run

    def _entry(self, name: str) -> list[str]:
        return ["application", "pados", "scope", self._scope, "name", name]

    def _lookup(self, name: str, address: str) -> bytes | None:
        status, output = self._call([self._tool, "lookup", *self._entry(name), "address", address], None, _READ_SECONDS)
        return output if status == 0 and output else None

    def _clear(self, name: str) -> None:
        self._call([self._tool, "clear", *self._entry(name)], None, _WRITE_SECONDS)

    def _known(self) -> dict[str, dict[str, str]]:
        try:
            found = json.loads(self._index.read_text(encoding="utf-8"))
            return {str(name): {"address": str(item["address"]), "saved_at": str(datetime.fromisoformat(item["saved_at"]))}
                    for name, item in found.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise KeyStoreError("KEY_STORE_INDEX_DAMAGED") from None

    def _write(self, known: Mapping[str, Mapping[str, str]]) -> None:
        temporary = self._index.with_name(f".{self._index.name}.{uuid4().hex}")
        try:
            make_private_folder(self._index.parent, parents=True, exist_ok=True)
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
                json.dump(known, handle, sort_keys=True)
            replace_with_retry(temporary, self._index)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise KeyStoreError("KEY_STORE_NOT_AVAILABLE") from None

    @contextmanager
    def _changing(self) -> Iterator[None]:
        """No other process changes the list meanwhile."""
        try:
            make_private_folder(self._index.parent, parents=True, exist_ok=True)
            with exclusive_lock(self._index.with_name(f"{self._index.name}.lock")):
                yield
        except (OSError, FsPolicyError):
            raise KeyStoreError("KEY_STORE_NOT_AVAILABLE") from None

    def save(self, name: str, value: bytes, address: str) -> None:
        with self._changing():
            self._save(self._known(), name, value, address)

    def _save(self, known: Mapping[str, Mapping[str, str]], name: str, value: bytes, address: str) -> None:
        if known.get(name, {}).get("address") != address:
            self._clear(name)  # an entry for another address would stay beside the new one
        self._write({**known, name: {"address": address, "saved_at": datetime.now(UTC).isoformat()}})
        status, _ = self._call([self._tool, "store", f"--label=PADOS {name}", *self._entry(name), "address", address], value,
                               _WRITE_SECONDS)
        if status != 0 or self._lookup(name, address) != value:
            raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")

    def read(self, name: str, address: str) -> bytes | None:
        found = self._lookup(name, address)
        if found is None and self._known().get(name, {}).get("address", address) != address:
            raise KeyStoreError("PROVIDER_KEY_FOR_ANOTHER_ADDRESS")
        return found

    def delete(self, name: str) -> bool:
        with self._changing():
            known = self._known()
            address = known.get(name, {}).get("address")
            existed = address is not None and self._lookup(name, address) is not None
            self._clear(name)
            if address is not None and self._lookup(name, address) is not None:
                raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")
            self._write({other: item for other, item in known.items() if other != name})
            return existed

    def clear(self) -> int:
        """Every entry of this scope, also one that the list does not name. A list that can not be read stops nothing: then the
        number is that of the entries it could not name, 0."""
        with self._changing():
            try:
                known = self._known()
            except KeyStoreError:
                known = {}
            there = [name for name, item in known.items() if self._lookup(name, item["address"]) is not None]
            self._call([self._tool, "clear", "application", "pados", "scope", self._scope], None, _WRITE_SECONDS)
            if any(self._lookup(name, known[name]["address"]) is not None for name in there):
                raise KeyStoreError("KEY_STORE_NOT_AVAILABLE")
            with suppress(KeyStoreError):  # the entries are gone; a name without one is never shown
                self._write({})
            return len(there)

    def entries(self) -> tuple[StoredKey, ...]:
        """Names whose entry is really there: a restored folder can name keys that this computer never had."""
        return tuple(StoredKey(name, datetime.fromisoformat(item["saved_at"]), item["address"])
                     for name, item in self._known().items() if self._lookup(name, item["address"]) is not None)


def backend(scope: str, index: Callable[[], Path]) -> Backend:
    """This system's store, or a refusal. There is no fallback. ``index`` is asked only where a list of names is needed."""
    if sys.platform == "win32":
        return CredentialManager(f"PADOS/{scope}/")
    if sys.platform != "linux":
        raise KeyStoreError("KEY_STORE_NOT_ON_THIS_SYSTEM")
    tool = find_program("secret-tool") if os.environ.get("DBUS_SESSION_BUS_ADDRESS") else None
    if tool is None:
        raise KeyStoreError("KEY_STORE_NO_SECRET_SERVICE")
    return SecretService(scope, index(), tool)
