# SPDX-License-Identifier: AGPL-3.0-only
"""The two steps that make an update safe: a verified backup before the databases change, and the way back.

``save`` writes a normal backup set (``pados.install.backup``) into ``PADOS_HOME/backups`` and reads it again. ``undo``
restores its databases into new ones and exchanges the names, so the configuration does not change. The changed
databases are kept under another name. Files are not exchanged: an update does not change them.
"""
from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.install import backup, backup_targets, database
from pados.install.backup_errors import BackupError

FOLDER = "backups"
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
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"before-update-{_stamp()}-from-{_UNSAFE.sub('_', version)[:40]}"
    without_projects = settings.model_copy(update={"product_workspace_root": ""})
    result = backup.create(without_projects, target, lanes=filled)
    backup.verify(target)
    return {"status": "SAVED", "path": str(target), "bytes": result["bytes"], "lanes": sorted(filled)}


def _disconnect(settings: Settings, name: str) -> None:
    backup_targets.query(settings, "postgres", "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE "
                         f"datname = '{name}' AND usename = current_user AND pid <> pg_backend_pid()")


def _rename(settings: Settings, old: str, new: str) -> None:
    if not backup_targets.NAME.fullmatch(old) or not backup_targets.NAME.fullmatch(new):
        raise BackupError("RESTORE_DATABASE_NAME_INVALID")
    _disconnect(settings, old)
    backup_targets.query(settings, "postgres", f'ALTER DATABASE "{old}" RENAME TO "{new}"', otherwise="DATABASE_NOT_RENAMED")


@contextmanager
def _exchanging(settings: Settings) -> Iterator[list[tuple[str, str]]]:
    """Collects the renames that were done, and takes them back in reverse order when one fails."""
    done: list[tuple[str, str]] = []
    try:
        yield done
    except BaseException:
        for old, new in reversed(done):
            _rename(settings, new, old)
        raise


def undo(settings: Settings, home: Path, source: Path) -> dict[str, Any]:
    """Give the databases back their content of the backup. A lane that was empty then is empty again."""
    manifest, stamp = backup.verify(source), _stamp()
    current = {lane.name: lane.database for lane in database.managed_lanes(settings)}
    saved = {str(item["lane"]): str(item["database"]) for item in manifest["databases"]}
    if not saved or any(current.get(lane) != name for lane, name in saved.items()):
        raise BackupError("BACKUP_OF_OTHER_DATABASES")
    scratch = home / "cache" / f"undo-{stamp}"
    client = backup.Tools()
    with backup_targets.new_targets(settings, client, manifest, suffix=f"undo{stamp}", files_to=scratch) as targets:
        for item in manifest["databases"]:
            with (source / str(item["path"])).open("rb") as dump:
                backup.restore_entry(settings, client, targets, item, iter(lambda: dump.read(1024 * 1024), b""))
    shutil.rmtree(scratch, ignore_errors=True)
    restored = dict(targets.databases)
    for lane, name in current.items():
        if lane not in restored:
            restored[lane] = backup_targets.restored_name(name, f"undo{stamp}")
            backup_targets.query(settings, "postgres", f'CREATE DATABASE "{restored[lane]}"', otherwise="RESTORE_DATABASE_NOT_CREATED")
    kept = {}
    with _exchanging(settings) as done:
        for lane, name in current.items():
            aside = backup_targets.restored_name(name, f"later{stamp}")
            for old, new in ((name, aside), (restored[lane], name)):
                _rename(settings, old, new)
                done.append((old, new))
            kept[lane] = aside
    return {"status": "UNDONE", "databases": sorted(current.values()), "kept_aside": kept}
