# SPDX-License-Identifier: AGPL-3.0-only
"""Where an installation keeps the secrets it generated or was given: the operating system's own credential store.

* Windows: the Credential Manager. Windows encrypts an entry for this Windows account (DPAPI); it does not roam.
* Linux: the desktop's Secret Service, through libsecret's ``secret-tool``, when both are there.
* Otherwise: one owner-only file per secret in ``PADOS_HOME/config/credentials``, protected like ``control.token``.

An entry belongs to one ``PADOS_HOME``: two installations of one account never share or overwrite one. This protects a
secret from other accounts and from a copied folder. It does not protect it from a program that runs as this account.

A value is never part of an error, a ``repr``, a log or a command line.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

from pados.identity.private_folders import make_private_folder
from pados.lifecycle.atomic_replace import replace_with_retry

DATABASE = "database"
CONTROL_TOKEN = "control-token"
ENV_PREFIX = "env/"
MAX_BYTES = 2560  # CRED_MAX_CREDENTIAL_BLOB_SIZE
REF_PREFIX = "secretref://os/"
_NAME = re.compile(r"^(?:[a-z][a-z0-9-]{0,40}|env/[A-Z][A-Z0-9_]{1,63})$")
_TOOL_SECONDS = 60


class CredentialError(RuntimeError):
    """``code`` is a closed word; it never holds a value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CredentialStore(Protocol):
    @property
    def kind(self) -> str: ...
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def remove(self, name: str) -> bool: ...
    def names(self) -> tuple[str, ...]: ...


def checked_name(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise CredentialError("CREDENTIAL_NAME_INVALID")
    return name


def checked_value(value: str) -> bytes:
    raw = value.encode("utf-8")
    if not raw or len(raw) > MAX_BYTES or any(ord(character) < 32 for character in value):
        raise CredentialError("CREDENTIAL_VALUE_INVALID")
    return raw


def home_id(home: Path) -> str:
    """One installation: its normalized place. A moved home has other entries; its database password is then renewed."""
    return hashlib.sha256(os.path.normcase(os.path.abspath(home)).encode("utf-8")).hexdigest()[:16]


class FileStore:
    """Owner-only files. On Windows the directory's protected ACL (made by the installer) is inherited."""

    kind = "PROTECTED_FILE"

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def _path(self, name: str) -> Path:
        return self._directory / checked_name(name).replace("/", ".")

    def get(self, name: str) -> str | None:
        try:
            return self._path(name).read_text(encoding="utf-8") or None
        except FileNotFoundError:
            return None
        except OSError:
            raise CredentialError("CREDENTIAL_NOT_READABLE") from None

    def set(self, name: str, value: str) -> None:
        raw, target = checked_value(value), self._path(name)
        temporary = target.with_name(f".{secrets.token_hex(8)}.tmp")
        try:
            make_private_folder(self._directory, parents=True, exist_ok=True)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            replace_with_retry(temporary, target)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise CredentialError("CREDENTIAL_NOT_WRITTEN") from None

    def remove(self, name: str) -> bool:
        try:
            self._path(name).unlink()
        except FileNotFoundError:
            return False
        except OSError:
            raise CredentialError("CREDENTIAL_NOT_REMOVED") from None
        return True

    def names(self) -> tuple[str, ...]:
        if not self._directory.is_dir():
            return ()
        found = (path.name.replace("env.", ENV_PREFIX, 1) for path in self._directory.iterdir() if path.is_file())
        return tuple(sorted(name for name in found if _NAME.fullmatch(name)))


Runner = Callable[[list[str], bytes | None], tuple[int, bytes]]


def _run_tool(arguments: list[str], given: bytes | None) -> tuple[int, bytes]:
    try:
        done = subprocess.run(arguments, input=given, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
                              timeout=_TOOL_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        raise CredentialError("CREDENTIAL_STORE_UNAVAILABLE") from None
    return done.returncode, done.stdout


class LibsecretStore:
    """The Secret Service through ``secret-tool``. The value goes through a pipe, never on the command line.

    The service has no way to list names without showing values, so the names (only those) are kept in a small file."""

    kind = "LIBSECRET"

    def __init__(self, home: Path, tool: str, run: Runner = _run_tool) -> None:
        self._tool, self._run, self._id = tool, run, home_id(home)
        self._index = home / "config" / "credential-names"

    def _attributes(self, name: str) -> list[str]:
        return ["application", "pados", "installation", self._id, "name", checked_name(name)]

    def get(self, name: str) -> str | None:
        status, output = self._run([self._tool, "lookup", *self._attributes(name)], None)
        return output.decode("utf-8") if status == 0 and output else None

    def set(self, name: str, value: str) -> None:
        raw = checked_value(value)
        status, _ = self._run([self._tool, "store", f"--label=PADOS {name}", *self._attributes(name)], raw)
        if status != 0 or self.get(name) != value:
            raise CredentialError("CREDENTIAL_NOT_WRITTEN")
        self._write_names({*self.names(), name})

    def remove(self, name: str) -> bool:
        existed = self.get(name) is not None
        self._run([self._tool, "clear", *self._attributes(name)], None)
        if self.get(name) is not None:
            raise CredentialError("CREDENTIAL_NOT_REMOVED")
        self._write_names(set(self.names()) - {name})
        return existed

    def names(self) -> tuple[str, ...]:
        try:
            lines = self._index.read_text(encoding="utf-8").split()
        except OSError:
            return ()
        return tuple(sorted(name for name in lines if _NAME.fullmatch(name)))

    def _write_names(self, names: Iterable[str]) -> None:
        self._index.parent.mkdir(parents=True, exist_ok=True)
        self._index.write_text("\n".join(sorted(names)) + "\n", encoding="utf-8")


def file_store(home: Path) -> FileStore:
    return FileStore(home / "config" / "credentials")


def store_for(home: Path) -> CredentialStore:
    """This platform's store for the installation at ``home``."""
    if sys.platform == "win32":
        from pados.install.credentials_windows import WindowsCredentialStore

        return WindowsCredentialStore(home_id(home))
    tool = shutil.which("secret-tool") if sys.platform == "linux" and os.environ.get("DBUS_SESSION_BUS_ADDRESS") else None
    if tool is None or file_store(home).names():  # an installation that began with files stays with files
        return file_store(home)
    return LibsecretStore(home, tool)


def installed_home() -> Path | None:
    """The home of the installation this process belongs to. A checkout has none and keeps to environment variables."""
    home = os.environ.get("PADOS_HOME", "").strip()
    return Path(home) if home and os.environ.get("PADOS_CONFIG_FILE", "").strip() else None


def stored_environment_value(name: str) -> str | None:
    """A key that the owner stored under the name of an environment variable, for this installation."""
    home = installed_home()
    if home is None or not _NAME.fullmatch(ENV_PREFIX + name):
        return None
    try:
        return store_for(home).get(ENV_PREFIX + name)
    except CredentialError:
        return None


def new_secret() -> str:
    return secrets.token_urlsafe(32)
