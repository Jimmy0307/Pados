# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-only JSON files of the extensions (``PADOS_EXTENSIONS_DIR``, default ``runtime/local/extensions``).

One frozen, versioned document per file. The folder is created with access for this account only; a change is made
under the store lock on the text as it is at that moment and written atomically. Anything unreadable fails closed. A
value that looks like a key refuses the write: a file names environment variables, never their values.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

from pados.connectivity.storage import atomic_write_json, store_lock
from pados.enterprise.secrets import looks_like_secret
from pados.identity.fs_security import make_private_directory

MAX_STORE_BYTES = 8 * 1024 * 1024
_CODE = re.compile(r"\b(?:MCP|SKILL|RUNTIME|EXTENSION)_[A-Z_]+\b")


RUNS_AS_ADMINISTRATOR = "MCP_RUNS_AS_ADMINISTRATOR"


class ExtensionError(Exception):
    """A refusal: one closed code, safe to show. It never carries a value that somebody typed or a server sent."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


Document = TypeVar("Document", bound=Record)


def strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in (str(key), *strings(item))]
    if isinstance(value, list | tuple):
        return [found for item in value for found in strings(item)]
    return [value] if isinstance(value, str) else []


def closed_code(exc: ValidationError, default: str) -> str:
    """The closed code a validator raised, never the refused value."""
    for error in exc.errors(include_input=False, include_url=False):
        found = _CODE.search(str(error.get("msg", "")))
        if found:
            return found.group()
    return default


class OwnerFile(Generic[Document]):
    def __init__(self, path: Path, model: type[Document], *, invalid: str) -> None:
        self.path = Path(path)
        self._model = model
        self._invalid = invalid

    def load(self) -> Document:
        """The stored document; a missing file is an empty one."""
        try:
            info = os.lstat(self.path)
        except FileNotFoundError:
            return self._model()
        except OSError:
            raise ExtensionError(self._invalid) from None
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STORE_BYTES:
            raise ExtensionError(self._invalid)
        try:
            return self._model.model_validate(json.loads(self.path.read_bytes()))
        except (OSError, ValueError, RecursionError):
            raise ExtensionError(self._invalid) from None

    def change(self, edit: Callable[[Document], Document]) -> Document:
        make_private_directory(self.path.parent)
        with store_lock(self.path):
            changed = self._model.model_validate(edit(self.load()).model_dump())
            document = changed.model_dump(mode="json")
            if any(looks_like_secret(item) for item in strings(document)):
                raise ExtensionError("EXTENSION_SETTINGS_CONTAIN_KEY_VALUE")
            if len(json.dumps(document)) > MAX_STORE_BYTES // 2:
                raise ExtensionError("EXTENSION_STORE_FULL")
            atomic_write_json(self.path, document)
            return changed
