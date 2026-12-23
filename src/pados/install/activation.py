# SPDX-License-Identifier: AGPL-3.0-only
"""Make an installation use a restored copy, and go back to what it used before.

Only names and places in ``config/pados.env`` change. The databases and folders used until then stay as they are, and
``config/activation.json`` remembers them, so ``pados restore --switch-back`` needs nothing from the owner.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.install import database
from pados.install.backup_errors import BackupError
from pados.install.config_edit import update_config, write_text

RECORD = "activation.json"
SCHEMA = "pados.install.activation.v1"
_LANE_SETTINGS = {"operational": ("db_name", "operational_database_name"), "corpus": ("corpus_database_name",),
                  "proof": ("product_database_name",)}


def default_targets(home: Path) -> tuple[str, Path]:
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    return f"r{stamp}", home / "data" / f"restored-{stamp}"


def _settings_of(settings: Settings, databases: dict[str, str]) -> Settings:
    changes = {field: name for lane, name in databases.items() for field in _LANE_SETTINGS.get(lane, ())}
    return settings.model_copy(update=changes)


def prepare(settings: Settings, databases: dict[str, str]) -> str:
    """Bring an older copy up to this version. The copy is new, so nothing that was in use is migrated."""
    copy = _settings_of(settings, databases)
    state = database.check(copy)
    if state["status"] == "UPGRADE_REQUIRED":
        return "MIGRATED" if database.upgrade(copy)["status"] == "CURRENT" else _refuse("RESTORED_COPY_NOT_MIGRATED")
    return "CURRENT" if state["status"] == "CURRENT" else _refuse("RESTORED_COPY_NOT_USABLE")


def _refuse(code: str) -> str:
    raise BackupError(code)


def activate(home: Path, settings: dict[str, str | None]) -> dict[str, Any]:
    before = update_config(home, settings, keep_copy=True)
    record = {"schema": SCHEMA, "activated_at": datetime.now(UTC).isoformat(), "before": before, "now": settings}
    write_text(home / "config" / RECORD, json.dumps(record, indent=1, sort_keys=True) + "\n")
    return {"status": "ACTIVATED", "before": before}


def switch_back(home: Path) -> dict[str, Any]:
    """Exchange once more. The record is turned round, so a second call returns to the restored copy."""
    try:
        record = json.loads((home / "config" / RECORD).read_text(encoding="utf-8"))
        before = dict(record["before"])
        if record["schema"] != SCHEMA or not all(value is None or isinstance(value, str) for value in before.values()):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise BackupError("NOTHING_TO_SWITCH_BACK") from None
    return {**activate(home, before), "status": "SWITCHED_BACK"}
