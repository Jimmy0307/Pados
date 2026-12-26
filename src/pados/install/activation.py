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
from pados.install.envfile import read_config
from pados.install.home import config_file

RECORD = "activation.json"
SCHEMA = "pados.install.activation.v1"
OTHERS_PENDING = "_OTHERS_PENDING"  # a database that was not in the backup, and is still the one in use, needs a migration
_LANE_SETTINGS = {"operational": ("db_name", "operational_database_name"), "corpus": ("corpus_database_name",),
                  "proof": ("product_database_name",)}


def default_targets(home: Path) -> tuple[str, Path]:
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    return f"r{stamp}", home / "data" / f"restored-{stamp}"


def _settings_of(settings: Settings, databases: dict[str, str]) -> Settings:
    changes = {field: name for lane, name in databases.items() for field in _LANE_SETTINGS.get(lane, ())}
    return settings.model_copy(update=changes)


def prepare(settings: Settings, databases: dict[str, str]) -> str:
    """Bring an older copy up to this version. Only the restored databases are migrated: a backup can lack one, and then the
    installation goes on with the one that it uses now. That one waits for ``pados update --migrate``, which saves it first."""
    copy, restored = _settings_of(settings, databases), frozenset(databases)
    state = database.check(copy)
    if state["status"] not in {"CURRENT", "UPGRADE_REQUIRED"}:
        return _refuse("RESTORED_COPY_NOT_USABLE")
    behind = {lane["lane"] for lane in state["lanes"] if lane["state"] != database.LaneState.CURRENT.value}
    if behind & restored and database.upgrade(copy, only=restored)["status"] != "CURRENT":
        return _refuse("RESTORED_COPY_NOT_MIGRATED")
    return ("MIGRATED" if behind & restored else "CURRENT") + (OTHERS_PENDING if behind - restored else "")


def _refuse(code: str) -> str:
    raise BackupError(code)


def _record(home: Path) -> dict[str, Any] | None:
    try:
        record = json.loads((home / "config" / RECORD).read_text(encoding="utf-8"))
        kept = [record["before"], record.get("original", record["before"])]
        if record["schema"] != SCHEMA or not all(value is None or isinstance(value, str) for item in kept for value in item.values()):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return dict(record)


def activate(home: Path, settings: dict[str, str | None]) -> dict[str, Any]:
    """``original`` is what was used before the first ``--activate``; a later one does not replace it.

    The record is written first: whatever stops in between, the way back is on disk. If the configuration then can not
    be changed, the record is put back too."""
    earlier = _record(home) or {}
    used = read_config(config_file(home))
    before = {key: used.get(key) for key in settings}
    original = {**before, **earlier.get("original", earlier.get("before", {}))}
    record = {"schema": SCHEMA, "activated_at": datetime.now(UTC).isoformat(), "before": before, "now": settings, "original": original}
    path = home / "config" / RECORD
    kept = path.read_text(encoding="utf-8") if path.is_file() else None
    write_text(path, json.dumps(record, indent=1, sort_keys=True) + "\n")
    try:
        update_config(home, settings, keep_copy=True)
    except BaseException:
        if kept is None:
            path.unlink(missing_ok=True)
        else:
            write_text(path, kept)
        raise
    return {"status": "ACTIVATED", "before": before}


def switch_back(home: Path, *, original: bool = False) -> dict[str, Any]:
    """Exchange once more. The record is turned round, so a second call returns to the restored copy. ``original`` goes back
    to what was used before the first of several restored copies."""
    record = _record(home)
    if record is None:
        raise BackupError("NOTHING_TO_SWITCH_BACK")
    wanted = record.get("original", record["before"]) if original else record["before"]
    return {**activate(home, wanted), "status": "SWITCHED_BACK"}
