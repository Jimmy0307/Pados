# SPDX-License-Identifier: AGPL-3.0-only
"""What PADOS keeps in the key store of the operating system (``os_key_store``), and the one way to get it back.

* **Keys of providers**, as an option beside environment variables. A provider names its key (``ACME_API_KEY``). At a call,
  an environment variable with that name is used first; without one, the key saved here under the same name, and only for
  the address it was saved for: a contract that names the same key but another host does not get it. Only
  ``pados provider-key`` writes one, for a person at the terminal.
* **Secrets of an installation** that PADOS made or was given for itself: the password of its database and the control
  token. They are bound to the installation, not to an address, and no provider can name them.

One installation is one scope: two installations of one account never share or overwrite a key. A value is read inside one
call and is never shown, logged, written to a file or put into a backup, an export or the environment of a child process.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from pados.enterprise.os_key_store import (
    VALUE_MAX,
    Backend,
    KeyStoreError,
    StoredKey,
    backend,
)
from pados.enterprise.secrets import EnvironmentSecretResolver, SecretValue, reserved_env_name
from pados.logging_config import get_logger

__all__ = ["DATABASE", "CONTROL_TOKEN", "InstallationSecrets", "KeyStore", "KeyStoreError", "ProviderKeyResolver", "StoredKey",
           "address_of", "checked_key", "checked_name", "delete_everything", "key_present", "scope_of"]
_LOG = get_logger("pados.enterprise.key_store")
KEY_MAX = 1200  # characters
DATABASE, CONTROL_TOKEN = "database", "control-token"
_PROVIDER = "provider-key/"
_THIS_INSTALLATION = "PADOS"  # stands where a provider key has its address: these are never sent to a provider
_CHECKOUT = "checkout"
_NAMES = "key-names.json"
_NAME = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
_ENV_REF = "secretref://env/"
_PORTS = {"https": 443, "http": 80}


def scope_of(home: Path | None) -> str:
    """One installation is its normalized folder. A moved folder has other entries: its keys are typed again."""
    if home is None:
        return _CHECKOUT
    return hashlib.sha256(os.path.normcase(os.path.abspath(home)).encode("utf-8")).hexdigest()[:16]


def _backend(home: Path | None) -> Backend:
    from pados.install.home import HomeError, optional_file  # local import: the installer imports this module

    try:
        return backend(scope_of(home), lambda: home / "config" / _NAMES if home else optional_file(_NAMES))
    except HomeError:
        raise KeyStoreError("KEY_STORE_NOT_AVAILABLE") from None


def _this_installation() -> Path | None:
    from pados.install.home import HomeError, installed_home

    try:
        return installed_home()
    except HomeError:
        raise KeyStoreError("KEY_STORE_NOT_AVAILABLE") from None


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


class KeyStore:
    """The provider keys of this installation. ``store`` is for tests."""

    def __init__(self, store: Backend | None = None) -> None:
        self._given = store

    @property
    def _store(self) -> Backend:
        return self._given or _backend(_this_installation())

    @property
    def kind(self) -> str:
        return self._store.kind

    def save(self, name: str, value: SecretValue, address: str) -> None:
        """Save or replace. The old value is gone afterwards."""
        self._store.save(_PROVIDER + checked_name(name), checked_key(value.reveal()).encode("ascii"), address_of(address))

    def read(self, name: str, address: str) -> SecretValue | None:
        """The key, if one is saved. Refused for every address but the one it was saved for."""
        wanted, found = address_of(address), None
        found = self._store.read(_PROVIDER + checked_name(name), wanted)
        if found is None:
            return None
        if not found.isascii():  # somebody else wrote the entry
            raise KeyStoreError("PROVIDER_KEY_INVALID")
        return SecretValue(found.decode("ascii"))

    def delete(self, name: str) -> bool:
        return self._store.delete(_PROVIDER + checked_name(name))

    def names(self) -> tuple[StoredKey, ...]:
        """Names, addresses and times; a value never leaves this module this way."""
        return tuple(sorted((StoredKey(item.name.removeprefix(_PROVIDER), item.saved_at, item.address)
                             for item in self._store.entries() if item.name.startswith(_PROVIDER)), key=lambda item: item.name))


class InstallationSecrets:
    """The database password and the control token of the installation at ``home``. For the installer's own code only."""

    def __init__(self, home: Path, store: Backend | None = None) -> None:
        self._store = store or _backend(home)

    @property
    def kind(self) -> str:
        return self._store.kind

    @staticmethod
    def _checked(name: str) -> str:
        if name not in {DATABASE, CONTROL_TOKEN}:
            raise KeyStoreError("INSTALLATION_SECRET_UNKNOWN")
        return name

    def get(self, name: str) -> str | None:
        found = self._store.read(self._checked(name), _THIS_INSTALLATION)
        return None if found is None else found.decode("utf-8", "replace")

    def set(self, name: str, value: str) -> None:
        raw = value.encode("utf-8")
        if not raw or len(raw) > VALUE_MAX or any(ord(character) < 32 for character in value):
            raise KeyStoreError("INSTALLATION_SECRET_INVALID")
        self._store.save(self._checked(name), raw, _THIS_INSTALLATION)

    def remove(self, name: str) -> bool:
        return self._store.delete(self._checked(name))


def delete_everything(home: Path, store: Backend | None = None) -> int:
    """Every entry of the installation at ``home``, its provider keys too: for deleting that installation."""
    found = store or _backend(home)
    return sum(found.delete(item.name) for item in found.entries())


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
