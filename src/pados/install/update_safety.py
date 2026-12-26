# SPDX-License-Identifier: AGPL-3.0-only
"""The two steps that make an update safe: a verified backup before the databases change, and the way back.

``save`` writes a normal backup set (``pados.install.backup``) into ``PADOS_HOME/backups`` and reads it again. ``undo``
restores its databases into new ones and exchanges the names, so the configuration does not change. The changed
databases are kept under another name. Files are not exchanged: an update does not change them.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.identity.private_folders import make_private_folder
from pados.install import backup, backup_targets, data_work, database
from pados.install.backup_errors import BackupError
from pados.install.config_edit import write_text

FOLDER = "backups"
EXCHANGE = Path("state") / "database-exchange.json"  # packages/cli/lib/recovery.js looks for it
EXCHANGE_SCHEMA = "pados.install.exchange.v1"
UNDO = Path("state") / "database-undo.json"  # the copies that an undo makes, written down before it makes them
UNDO_SCHEMA = "pados.install.undo.v1"
_UNDO_NAME = re.compile(r"_(undo\d{14})$")
_UNDO_FOLDER = re.compile(r"undo-\d{14}")
_WITH_DATA = frozenset({database.LaneState.CURRENT, database.LaneState.UPGRADE_AVAILABLE})
_UNSAFE = re.compile(r"[^0-9A-Za-z.-]")


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d%H%M%S")


def save(settings: Settings, home: Path, version: str) -> dict[str, Any]:
    """Without project folders: they are large, belong to the owner and are not touched by an update."""
    lanes = [database.lane_status(settings, lane) for lane in database.managed_lanes(settings)]
    if any(item.state not in _WITH_DATA | {database.LaneState.UNINITIALIZED} for item in lanes):
        raise BackupError("DATABASE_NOT_READABLE")
    filled = frozenset(item.lane for item in lanes if item.state in _WITH_DATA)
    if not filled:
        return {"status": "NOTHING_TO_SAVE", "path": None}
    folder = home / FOLDER
    make_private_folder(folder, exist_ok=True)
    target = folder / f"before-update-{_stamp()}-from-{_UNSAFE.sub('_', version)[:40]}"
    without_projects = settings.model_copy(update={"product_workspace_root": ""})
    result = backup.create(without_projects, target, lanes=filled)
    backup.verify(target)
    _flush(target)
    return {"status": "SAVED", "path": str(target), "bytes": result["bytes"], "lanes": sorted(filled)}


def _flush(folder: Path) -> None:
    """The backup is on the disk before the migration begins, also if the power fails then."""
    for path in folder.rglob("*"):
        if path.is_file():
            with path.open("r+b") as handle:
                os.fsync(handle.fileno())


def _rename(settings: Settings, old: str, new: str) -> None:
    if not backup_targets.NAME.fullmatch(old) or not backup_targets.NAME.fullmatch(new):
        raise BackupError("RESTORE_DATABASE_NAME_INVALID")
    data_work.disconnect(settings, old)
    backup_targets.query(settings, "postgres", f'ALTER DATABASE "{old}" RENAME TO "{new}"', otherwise="DATABASE_NOT_RENAMED")


def _names(settings: Settings) -> set[str]:
    return {str(name) for name in backup_targets.query(settings, "postgres", "SELECT datname FROM pg_database")}


def _exchange(settings: Settings, home: Path, source: Path, steps: list[tuple[str, str]]) -> None:
    """Rename in this order, all or nothing. A killed run is completed by ``finish_exchange``: the steps are written down
    first, and every new name is unique, so the names that exist show which steps were done."""
    write_text(home / EXCHANGE, json.dumps({"schema": EXCHANGE_SCHEMA, "backup": str(source), "steps": steps}) + "\n")
    done: list[tuple[str, str]] = []
    try:
        for old, new in steps:
            _rename(settings, old, new)
            done.append((old, new))
    except BaseException:
        for old, new in reversed(done):
            _rename(settings, new, old)
        (home / EXCHANGE).unlink()
        raise
    (home / EXCHANGE).unlink()


def finish_exchange(settings: Settings, home: Path) -> str | None:
    """Complete an exchange that was killed. Returns the backup it belongs to, or ``None`` when there was none."""
    try:
        text = (home / EXCHANGE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        record = json.loads(text)
        steps = [(str(old), str(new)) for old, new in record["steps"]]
        if record["schema"] != EXCHANGE_SCHEMA:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise BackupError("EXCHANGE_RECORD_INVALID") from None
    for old, new in steps:
        names = _names(settings)
        if old in names and new not in names:
            _rename(settings, old, new)
        elif new not in names:
            raise BackupError("EXCHANGE_NOT_COMPLETED")
    (home / EXCHANGE).unlink()
    return str(record["backup"])


def _recorded(home: Path) -> tuple[set[str], set[str]]:
    """Databases and folders that an undo made and did not put to use. A damaged record names nothing: a name alone never
    proves whose database it is, because ``pados restore --suffix`` accepts the same ones."""
    try:
        record = json.loads((home / UNDO).read_text(encoding="utf-8"))
        databases, folders = {str(name) for name in record["databases"]}, {str(name) for name in record["folders"]}
        if record["schema"] != UNDO_SCHEMA or not all(backup_targets.NAME.fullmatch(name) and _UNDO_NAME.search(name) for name in databases) \
                or not all(_UNDO_FOLDER.fullmatch(name) for name in folders):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return set(), set()
    return databases, folders


def _record(home: Path, databases: set[str], folders: set[str]) -> None:
    if databases or folders:
        write_text(home / UNDO, json.dumps({"schema": UNDO_SCHEMA, "databases": sorted(databases), "folders": sorted(folders)}) + "\n")
    else:
        (home / UNDO).unlink(missing_ok=True)


def _drop_leftovers(settings: Settings, home: Path) -> None:
    """Copies of a backup that a killed ``undo`` had not put to use yet. The backup itself is still there."""
    databases, folders = _recorded(home)
    if not databases and not folders:
        return
    in_use = {settings.db_name, *(lane.database for lane in database.managed_lanes(settings))}
    for name in sorted(databases & _names(settings) - in_use):
        backup_targets.query(settings, "postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    for folder in folders:
        shutil.rmtree(home / "cache" / folder, ignore_errors=True)
    _record(home, set(), set())


def undo_copies(settings: Settings, home: Path) -> dict[str, list[str]]:
    """What is named like a copy of an undo and stands in no record: of an earlier version, or of a person. PADOS only names it."""
    databases, folders = _recorded(home)
    lanes = [lane.database for lane in database.managed_lanes(settings)]
    found = {name for name in _names(settings) if (stamp := _UNDO_NAME.search(name))
             and any(name == backup_targets.restored_name(lane, stamp[1]) for lane in lanes)}
    return {"databases": sorted(found - databases),
            "folders": sorted(str(path) for path in (home / "cache").glob("undo-*") if path.name not in folders)}


def recover(settings: Settings, home: Path, source: Path | None) -> dict[str, Any]:
    """After an update that was killed: the databases get the content of its backup, whatever the update had done."""
    finished = finish_exchange(settings, home)
    _drop_leftovers(settings, home)
    if source is None or finished == str(source):
        return {"status": "UNDONE" if finished else "NOTHING_TO_RECOVER"}
    return undo(settings, home, source)


def undo(settings: Settings, home: Path, source: Path) -> dict[str, Any]:
    """Give the databases back their content of the backup. A lane that was empty then is empty again."""
    manifest, stamp = backup.verify(source), _stamp()
    current = {lane.name: lane.database for lane in database.managed_lanes(settings)}
    saved = {str(item["lane"]): str(item["database"]) for item in manifest["databases"]}
    if not saved or any(current.get(lane) != name for lane, name in saved.items()):
        raise BackupError("BACKUP_OF_OTHER_DATABASES")
    copies, scratch = {backup_targets.restored_name(name, f"undo{stamp}") for name in current.values()}, f"undo-{stamp}"
    if copies & _names(settings):
        raise BackupError("RESTORE_DATABASE_EXISTS")  # before the record, which must never name a database that was there
    databases, folders = _recorded(home)
    _record(home, databases | copies, folders | {scratch})
    restored = _restored(settings, home, source, manifest, current, f"undo{stamp}")
    kept = {lane: backup_targets.restored_name(name, f"later{stamp}") for lane, name in current.items()}
    _exchange(settings, home, source, [step for lane, name in current.items() for step in
                                       ((name, kept[lane]), (restored[lane], name))])
    _record(home, databases - copies, folders - {scratch})
    return {"status": "UNDONE", "databases": sorted(current.values()), "kept_aside": kept}


def _restored(settings: Settings, home: Path, source: Path, manifest: dict[str, Any], current: dict[str, str],
              suffix: str) -> dict[str, str]:
    """The content of the backup in new databases, and an empty one for a lane that had none."""
    scratch = home / "cache" / suffix.replace("undo", "undo-")
    client = backup.Tools()
    with backup_targets.new_targets(settings, client, manifest, suffix=suffix, files_to=scratch) as targets:
        for item in manifest["databases"]:
            with (source / str(item["path"])).open("rb") as dump:
                backup.restore_entry(settings, client, targets, item, iter(lambda: dump.read(1024 * 1024), b""))
    shutil.rmtree(scratch, ignore_errors=True)
    restored = dict(targets.databases)
    for lane, name in current.items():
        if lane not in restored:
            restored[lane] = backup_targets.restored_name(name, suffix)
            backup_targets.query(settings, "postgres", f'CREATE DATABASE "{restored[lane]}"', otherwise="RESTORE_DATABASE_NOT_CREATED")
    return restored
