# SPDX-License-Identifier: AGPL-3.0-only
"""The control token of an installation: in the key store of the system, or in ``config/control.token`` as earlier versions do.

A system without a key store (a Linux server without a desktop) keeps to that file, which only the owner can read."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from pados.control.security import token_hash
from pados.enterprise.key_store import CONTROL_TOKEN, InstallationSecrets, KeyStoreError
from pados.identity.fs_security import create_private_file
from pados.install.config_edit import update_config
from pados.install.home import CONTROL_TOKEN_FILE
from pados.lifecycle.atomic_replace import replace_with_retry

HASH_KEY = "PADOS_CONTROL_API_TOKEN_HASH"
FILE_KIND = "CONTROL_TOKEN_FILE"
_NO_KEY_STORE = frozenset({"KEY_STORE_NOT_ON_THIS_SYSTEM", "KEY_STORE_NO_SECRET_SERVICE"})


def no_key_store(error: KeyStoreError) -> bool:
    """This system has none, so nothing can be in it. Any other error means that nobody knows."""
    return error.code in _NO_KEY_STORE


def stored(home: Path) -> str | None:
    try:
        return InstallationSecrets(home).get(CONTROL_TOKEN)
    except KeyStoreError as error:
        if no_key_store(error):
            return None
        raise


def read(home: Path) -> str | None:
    """The file of an existing installation comes first: its owner may have scripts that read it."""
    try:
        value = (home / "config" / CONTROL_TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    return value or stored(home)


def _write_file(home: Path, token: str) -> None:
    target = home / "config" / CONTROL_TOKEN_FILE
    temporary = target.with_name(f".{secrets.token_hex(8)}.tmp")
    try:
        with os.fdopen(create_private_file(temporary), "w", encoding="ascii") as handle:
            handle.write(f"{token}\n")
        replace_with_retry(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def rotate(home: Path) -> str:
    """A new token; the configuration gets its hash, and with a key store an old file goes away. The old token and every
    session made with it end when PADOS starts again. Returns where it is kept, never the token."""
    token = secrets.token_urlsafe(32)
    try:
        store = InstallationSecrets(home)
        store.set(CONTROL_TOKEN, token)
    except KeyStoreError as error:
        if not no_key_store(error):
            raise
        _write_file(home, token)
        update_config(home, {HASH_KEY: token_hash(token)})
        return FILE_KIND
    update_config(home, {HASH_KEY: token_hash(token)})
    (home / "config" / CONTROL_TOKEN_FILE).unlink(missing_ok=True)
    return store.kind
