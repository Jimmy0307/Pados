# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's settings file: the few settings the Control Center may change, read by ``pados.config`` at start.

Precedence: process environment, then this file, then ``.env``, then the built-in default. So whoever starts the
process keeps the last word, and a value saved on the settings page is not silently hidden by an old ``.env`` line.

Only the keys in ``EDITABLE`` are read. A file that holds anything else, or that can not be read, stops the start with
``SETTINGS_FILE_INVALID``: running with other limits than the ones the owner saved would be a silent change. Delete
the file to go back to the defaults. It never holds a secret, a path, an address or a database name.

This module is imported by ``pados.config``, so it imports nothing from PADOS.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA = "pados.owner-settings.v1"
FILE_VARIABLE = "PADOS_SETTINGS_FILE"
DEFAULT_FILE = "runtime/local/settings.json"
MAX_BYTES = 256 * 1024
EDITABLE = (
    "PADOS_LOG_LEVEL",
    "PADOS_APPROVAL_TTL_SECONDS",
    "PADOS_STEP_DRIVER_ENABLED",
    "PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS",
    "PADOS_IDENTITY_SESSION_TTL_SECONDS",
    "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS",
)


class OwnerSettingsError(ValueError):
    code = "SETTINGS_FILE_INVALID"


def read_document(path: Path) -> dict[str, Any]:
    """The stored document, or an empty one when there is no file."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {"schema": SCHEMA, "revision": 0, "values": {}, "history": []}
    except OSError as exc:
        raise OwnerSettingsError("SETTINGS_FILE_INVALID: the owner settings file can not be read") from exc
    try:
        document = json.loads(raw) if len(raw) <= MAX_BYTES else None
    except ValueError:
        document = None
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or not _valid(document):
        raise OwnerSettingsError("SETTINGS_FILE_INVALID: the owner settings file is damaged; correct or delete it")
    return document


def _valid(document: dict[str, Any]) -> bool:
    values, revision = document.get("values"), document.get("revision")
    return (isinstance(values, dict) and isinstance(revision, int) and not isinstance(revision, bool)
            and isinstance(document.get("history"), list) and set(values) <= set(EDITABLE)
            and all(isinstance(value, str) for value in values.values()))


def stored_values(path: Path) -> dict[str, str]:
    return dict(read_document(path)["values"])
