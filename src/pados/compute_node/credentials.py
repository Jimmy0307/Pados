# SPDX-License-Identifier: AGPL-3.0-only
"""Node credentials in files that only the owner can read.

``secretref://pados-node/<name>`` names ``<state_dir>/credentials/<name>.secret``. The directory is checked every time a
credential is read: one that other accounts can open gives none. Any other reference goes to the environment, as before.
"""
from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

from pados.enterprise.secrets import EnvironmentSecretResolver, SecretResolver, SecretValue
from pados.identity import fs_security

REF_PREFIX = "secretref://pados-node/"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MIN_CREDENTIAL_CHARS = 32


class CredentialStoreInsecure(PermissionError):
    pass


def new_credential() -> str:
    return secrets.token_urlsafe(32)


class NodeCredentialStore:
    def __init__(self, state_dir: Path) -> None:
        self.directory = state_dir / "credentials"

    def _path(self, name: str) -> Path:
        if not _NAME.fullmatch(name):
            raise ValueError("NODE_CREDENTIAL_NAME_INVALID")
        return self.directory / f"{name}.secret"

    def _protected(self) -> None:
        try:
            reason = fs_security.problem(self.directory)
        except (OSError, fs_security.StoreInsecure):
            reason = "unreadable"
        if reason is not None:
            raise CredentialStoreInsecure("NODE_CREDENTIAL_STORE_INSECURE")

    def save(self, name: str, value: str) -> str:
        """Store one credential and return its reference; a credential of the same name is replaced."""
        if len(value) < MIN_CREDENTIAL_CHARS or not value.isascii() or not value.isprintable():
            raise ValueError("NODE_CREDENTIAL_INVALID")
        path = self._path(name)
        if not self.directory.exists():
            fs_security.make_private_directory(self.directory)
        self._protected()
        staged = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
        with os.fdopen(fs_security.create_private_file(staged), "wb") as stream:
            stream.write(value.encode("ascii"))
        os.replace(staged, path)
        return REF_PREFIX + name

    def read(self, name: str) -> str | None:
        path = self._path(name)
        if not path.is_file() or path.is_symlink():
            return None
        self._protected()
        return path.read_text(encoding="ascii").strip() or None

    def remove(self, name: str) -> None:
        self._path(name).unlink(missing_ok=True)


class NodeSecretResolver:
    def __init__(self, state_dir: Path, fallback: SecretResolver | None = None) -> None:
        self._store = NodeCredentialStore(state_dir)
        self._fallback = fallback or EnvironmentSecretResolver()

    def resolve(self, ref: str) -> SecretValue | None:
        if not ref.startswith(REF_PREFIX):
            return self._fallback.resolve(ref)
        try:
            value = self._store.read(ref.removeprefix(REF_PREFIX))
        except (OSError, ValueError, CredentialStoreInsecure):
            return None  # an unusable store gives no credential; the caller reports it as unavailable
        return None if value is None else SecretValue(value)
