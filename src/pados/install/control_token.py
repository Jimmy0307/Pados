# SPDX-License-Identifier: AGPL-3.0-only
"""The control token of an installation: in the credential store, or in ``config/control.token`` as earlier versions do."""
from __future__ import annotations

from pathlib import Path

from pados.control.security import token_hash
from pados.install import credentials
from pados.install.config_edit import update_config
from pados.install.home import CONTROL_TOKEN_FILE

HASH_KEY = "PADOS_CONTROL_API_TOKEN_HASH"


def stored(home: Path) -> str | None:
    return credentials.store_for(home).get(credentials.CONTROL_TOKEN)


def read(home: Path) -> str | None:
    """The file of an existing installation comes first: its owner may have scripts that read it."""
    try:
        value = (home / "config" / CONTROL_TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    return value or stored(home)


def rotate(home: Path) -> str:
    """A new token in the credential store; the configuration gets its hash, and an old file goes away. The old token and
    every session made with it end when PADOS starts again. Returns the kind of the store, never the token."""
    store, token = credentials.store_for(home), credentials.new_secret()
    store.set(credentials.CONTROL_TOKEN, token)
    update_config(home, {HASH_KEY: token_hash(token)})
    (home / "config" / CONTROL_TOKEN_FILE).unlink(missing_ok=True)
    return store.kind
