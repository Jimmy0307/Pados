# SPDX-License-Identifier: AGPL-3.0-only
"""The two steps that make an update safe: a verified backup before the databases change, and the way back.

``save`` writes a normal backup set (``pados.install.backup``) into ``PADOS_HOME/backups`` and reads it again. ``undo``
restores its databases into new ones and exchanges the names, so the configuration does not change. The changed
databases are kept under another name. Files are not exchanged: an update does not change them.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.identity.private_folders import make_private_folder
from pados.install import backup, backup_targets, data_work, database
from pados.install.backup_errors import BackupError
from pados.install.backup_process import disk_code
from pados.install.config_edit import write_text

FOLDER = "backups"
EXCHANGE = Path("state") / "database-exchange.json"  # packages/cli/lib/recovery.js looks for it
EXCHANGE_SCHEMA = "pados.install.exchange.v1"
# The numbers of the undos of this installation that have not ended. Each copy that an undo makes carries its number: a database in
# its comment, a folder in a file. Only that mark permits to delete one. A name proves nothing: another program, or another PADOS on
# the same server, can have used it first. (The first form, ``.v1``, held names and is not used any more.)
UNDO = Path("state") / "database-undo.json"
UNDO_SCHEMA = "pados.install.undo.v2"
_COPY_OF = "pados: copy of an undo "  # the comment, with the number behind it
SCRATCH_MARK = "pados-undo.json"  # packages/cli/lib/own-files.js looks for it
SCRATCH_SCHEMA = "pados.install.undo-folder.v1"
_FILES = "files"  # where a restore works, inside the marked folder
_NUMBER = re.compile(r"[0-9a-f]{32}")
_UNDO_NAME = re.compile(r"_(undo\d{14})$")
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


def _recorded(home: Path) -> set[str]:
    """The numbers of undos that did not end. A damaged record names nothing."""
    try:
        record = json.loads((home / UNDO).read_text(encoding="utf-8"))
        numbers = {str(number) for number in record["undos"]}
        if record["schema"] != UNDO_SCHEMA or not all(_NUMBER.fullmatch(number) for number in numbers):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return numbers


def _record(home: Path, numbers: set[str]) -> None:
    if numbers:
        write_text(home / UNDO, json.dumps({"schema": UNDO_SCHEMA, "undos": sorted(numbers)}) + "\n")
    else:
        (home / UNDO).unlink(missing_ok=True)


def _in_use(settings: Settings) -> set[str]:
    return {settings.db_name, *(lane.database for lane in database.managed_lanes(settings))}


def _own_databases(settings: Settings, numbers: set[str]) -> set[str]:
    """The copies of these undos that were not put to use: one in use has another name, and keeps it when it is set aside later."""
    if not numbers:
        return set()
    marks = {f"{_COPY_OF}{number}" for number in numbers}
    return {name for name, comment in backup_targets.commented(settings, f"{_COPY_OF}%").items()
            if comment in marks and _UNDO_NAME.search(name)} - _in_use(settings)


def _number_of(folder: Path) -> str | None:
    """The number in the mark of a folder that an undo made. One that was renamed or copied is somebody's own, and so is a link."""
    if backup.is_link(folder):
        return None
    try:
        mark = json.loads((folder / SCRATCH_MARK).read_text(encoding="utf-8"))
        return str(mark["undo"]) if mark["schema"] == SCRATCH_SCHEMA and mark["folder"] == folder.name else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _own_folders(home: Path, numbers: set[str]) -> set[Path]:
    return {path for path in (home / "cache").glob("undo-*") if _number_of(path) in numbers}


def _new_scratch(home: Path, stamp: str, number: str) -> Path:
    folder = home / "cache" / f"undo-{stamp}"
    try:
        make_private_folder(folder, parents=True)  # refuses one that is there
        (folder / SCRATCH_MARK).write_text(json.dumps({"schema": SCRATCH_SCHEMA, "folder": folder.name, "undo": number}), encoding="utf-8")
    except FileExistsError:
        raise BackupError("RESTORE_DIRECTORY_EXISTS") from None
    except OSError as error:
        raise BackupError(disk_code(error, "RESTORE_NOT_WRITTEN")) from None
    return folder


def _remove_scratch(folder: Path) -> None:
    """An undo leaves no file in it: its copies of a dump have no name. A folder with anything else in it stays, with its mark."""
    with contextlib.suppress(OSError):
        if (folder / _FILES).exists():
            (folder / _FILES).rmdir()
        if [path.name for path in folder.iterdir()] == [SCRATCH_MARK]:
            (folder / SCRATCH_MARK).unlink()
            folder.rmdir()


def _drop_leftovers(settings: Settings, home: Path) -> None:
    """Copies of a backup that a killed ``undo`` had not put to use yet. The backup itself is still there. What was ended between
    making a copy and marking it cannot be proved any more: ``undo_copies`` names it."""
    numbers = _recorded(home)
    if not numbers:
        return
    for name in sorted(_own_databases(settings, numbers)):
        backup_targets.drop(settings, name)
    for folder in _own_folders(home, numbers):
        _remove_scratch(folder)
    _record(home, set())


def _unmark(settings: Settings) -> None:
    """A copy that is in use now is an ordinary database. The name alone protects it already, so a failure here is no failure."""
    with contextlib.suppress(BackupError):
        for name in sorted(_in_use(settings) & backup_targets.commented(settings, f"{_COPY_OF}%").keys()):
            backup_targets.set_comment(settings, name, None)


def undo_folders(home: Path) -> list[str]:
    """Folders named like the one of an undo that cannot be proved to be ours: of an earlier version, or of a person."""
    own = _own_folders(home, _recorded(home))
    return sorted(str(path) for path in (home / "cache").glob("undo-*") if path not in own)


def undo_databases(settings: Settings, home: Path) -> list[str]:
    """The same for databases. PADOS only names them."""
    lanes = [lane.database for lane in database.managed_lanes(settings)]
    found = {name for name in _names(settings) if (stamp := _UNDO_NAME.search(name))
             and any(name == backup_targets.restored_name(lane, stamp[1]) for lane in lanes)}
    return sorted(found - _own_databases(settings, _recorded(home)))


def undo_copies(settings: Settings, home: Path) -> dict[str, list[str]]:
    return {"databases": undo_databases(settings, home), "folders": undo_folders(home)}


def recover(settings: Settings, home: Path, source: Path | None) -> dict[str, Any]:
    """After an update that was killed: the databases get the content of its backup, whatever the update had done."""
    finished = finish_exchange(settings, home)
    if finished:
        _unmark(settings)
    _drop_leftovers(settings, home)
    if source is None or finished == str(source):
        return {"status": "UNDONE" if finished else "NOTHING_TO_RECOVER"}
    return undo(settings, home, source)


def _same_databases(settings: Settings, manifest: dict[str, Any]) -> dict[str, str]:
    """The databases in use, when the backup is of them. An activated restore uses others, under other names."""
    current = {lane.name: lane.database for lane in database.managed_lanes(settings)}
    saved = {str(item["lane"]): str(item["database"]) for item in manifest["databases"]}
    if not saved or any(current.get(lane) != name for lane, name in saved.items()):
        raise BackupError("BACKUP_OF_OTHER_DATABASES")
    return current


def check(settings: Settings, source: Path) -> dict[str, Any]:
    """What ``undo`` would refuse, before a command writes down that it began."""
    _same_databases(settings, backup.verify(source))
    return {"status": "SAME_DATABASES"}


def undo(settings: Settings, home: Path, source: Path) -> dict[str, Any]:
    """Give the databases back their content of the backup. A lane that was empty then is empty again."""
    manifest, stamp = backup.verify(source), _stamp()
    current = _same_databases(settings, manifest)
    if {backup_targets.restored_name(name, f"undo{stamp}") for name in current.values()} & _names(settings):
        raise BackupError("RESTORE_DATABASE_EXISTS")
    number = secrets.token_hex(16)
    _record(home, _recorded(home) | {number})  # nothing carries it yet, so it permits nothing until this undo marks what it made
    scratch = _new_scratch(home, stamp, number)
    try:
        restored = _restored(settings, scratch / _FILES, source, manifest, current, f"undo{stamp}", f"{_COPY_OF}{number}")
    finally:
        _remove_scratch(scratch)
    kept = {lane: backup_targets.restored_name(name, f"later{stamp}") for lane, name in current.items()}
    _exchange(settings, home, source, [step for lane, name in current.items() for step in
                                       ((name, kept[lane]), (restored[lane], name))])
    _unmark(settings)
    _record(home, _recorded(home) - {number})
    return {"status": "UNDONE", "databases": sorted(current.values()), "kept_aside": kept}


def _restored(settings: Settings, files_to: Path, source: Path, manifest: dict[str, Any], current: dict[str, str],
              suffix: str, mark: str) -> dict[str, str]:
    """The content of the backup in new databases, and an empty one for a lane that had none."""
    client = backup.Tools()
    with backup_targets.new_targets(settings, client, manifest, suffix=suffix, files_to=files_to, mark=mark) as targets:
        for item in manifest["databases"]:
            backup.restore_dump(settings, client, targets, item, source)
    restored = dict(targets.databases)
    for lane, name in current.items():
        if lane not in restored:
            restored[lane] = backup_targets.restored_name(name, suffix)
            backup_targets.query(settings, "postgres", f'CREATE DATABASE "{restored[lane]}"', otherwise="RESTORE_DATABASE_NOT_CREATED")
            backup_targets.set_comment(settings, restored[lane], mark)
    return restored
