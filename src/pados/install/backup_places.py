# SPDX-License-Identifier: AGPL-3.0-only
"""Files that the databases name by their full path: where they were, and where a restore put them.

A project folder and the outputs of a run are stored in the databases with an absolute path. A restored database would go
on naming the folders of the computer the backup came from. The manifest therefore records where each saved store lay, and
the restore writes the new places into the NEW databases, before they are given out. The databases a backup was made from
are never changed, and neither is a record of what happened (events, audit, the folder a finished job ran in).

Objects of the proof database are immutable records; ``pados.object_location`` finds those by content.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, lane_settings
from pados.install.backup_errors import BackupError

# (table, column): everything PADOS opens again by a stored path, in the operational and the corpus database.
LOCATORS = (("projects", "root_path"), ("context_project_registry", "canonical_root"), ("context_sources", "canonical_path"),
            ("worker_job_artifacts", "path"), ("memory_artifacts", "canonical_path"))
FOLDERS = frozenset({"projects", "context_project_registry"})
SETTINGS_OF_STORES = {
    "artifacts": "PADOS_ARTIFACT_ROOT", "product-objects": "PADOS_PRODUCT_OBJECT_ROOT", "projects": "PADOS_PRODUCT_WORKSPACE_ROOT",
    "corpus-objects": "PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT", "corpus-staging": "PADOS_CORPUS_APPROVED_STAGING_ROOT",
    "extensions": "PADOS_EXTENSIONS_DIR"}
SETTINGS_OF_LANES = {"operational": ("PADOS_DB_NAME", "PADOS_OPERATIONAL_DATABASE_NAME"), "corpus": ("PADOS_CORPUS_DATABASE_NAME",),
                     "proof": ("PADOS_PRODUCT_DATABASE_NAME",)}


def parsed(stored: str) -> PurePath:
    """A path as the computer meant it that wrote it, which may have been another kind of computer."""
    windows = PureWindowsPath(stored)
    return windows if windows.drive else PurePosixPath(stored)


def places_of(candidates: dict[str, Path], saved: dict[str, Path]) -> dict[str, dict[str, str]]:
    """For each store that exists: its place on this computer and the saved store (and folder) that holds it."""
    places = {}
    for name, path in candidates.items():
        if name not in SETTINGS_OF_STORES:
            continue
        if holder := next((other for other, root in saved.items() if path.is_relative_to(root)), None):
            places[name] = {"was": str(path), "store": holder, "folder": path.relative_to(saved[holder]).as_posix()}
    try:
        return checked_places({"places": places})  # what a restore would refuse is refused before anything is saved
    except ValueError:
        raise BackupError("BACKUP_FOLDER_NAME") from None


def _one_line(text: str) -> bool:
    """No control character, line break or half character; every space and letter that a person can put in a name is fine."""
    return not any(unicodedata.category(character) in {"Cc", "Cs", "Zl", "Zp"} for character in text)


def _inside(folder: str) -> bool:
    """A folder below its store on every kind of computer: no drive, root, stream, parent or control character."""
    return _one_line(folder) and not set(folder) & set('\\:') and not folder.startswith("/") \
        and ".." not in PurePosixPath(folder).parts


def checked_places(manifest: dict[str, Any]) -> dict[str, dict[str, str]]:
    """The recorded places; a backup made before they were recorded has none."""
    places = manifest.get("places", {})
    for place in places.values():
        if place["store"] not in SETTINGS_OF_STORES or not parsed(place["was"]).is_absolute():
            raise ValueError
        if not _one_line(place["was"]) or not _inside(place["folder"]):
            raise ValueError
    if not places.keys() <= SETTINGS_OF_STORES.keys():
        raise ValueError
    return {str(name): dict(place) for name, place in places.items()}


def stores_without_a_place(manifest: dict[str, Any]) -> list[str]:
    """Stores with saved files whose place is not recorded: an early backup. Its databases name the files where they lay then, and
    nobody can say which of the restored files is meant."""
    saved = {str(item["path"]).split("/")[1] for item in manifest["files"] if str(item["path"]).startswith("files/")}
    return sorted(saved & SETTINGS_OF_STORES.keys() - manifest.get("places", {}).keys())


def _new_place(files: Path, place: dict[str, str]) -> Path:
    store = files / place["store"]
    target = store / place["folder"]
    if not target.is_relative_to(store):
        raise ValueError("PLACE_OUTSIDE_ITS_STORE")
    return target


def moved(stored: str, places: Iterable[dict[str, str]], files: Path) -> str | None:
    """The new text of a stored path, or ``None`` when it lay in no saved store. A path of a saved store moves also when
    its file is not there: it must never go on naming the original."""
    old = parsed(stored)
    for place in places:
        root = parsed(place["was"])
        if type(old) is type(root) and old.is_relative_to(root) and ".." not in old.parts:
            target = _new_place(files, place).joinpath(*old.relative_to(root).parts)
            return target.as_posix() if "/" in stored else str(target)
    return None


def _exists(connection: Connection, table: str) -> bool:
    return connection.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": table}).scalar_one() is True


def _relocate(connection: Connection, places: list[dict[str, str]], files: Path) -> int:
    changed = 0
    for table, column in LOCATORS:
        if not _exists(connection, table):
            continue
        rows = connection.execute(text(f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL")).scalars().all()
        for old in rows:
            if (new := moved(str(old), places, files)) is not None:
                if table in FOLDERS:  # an empty project folder leaves no file in a backup
                    Path(new).mkdir(parents=True, exist_ok=True)
                changed += connection.execute(text(f"UPDATE {table} SET {column} = :new WHERE {column} = :old"),
                                              {"new": new, "old": old}).rowcount
    return changed


def moved_folder(stored: str, before: str, now: Path) -> str | None:
    """The new text of a path below a folder that was carried from ``before`` to ``now``; ``None`` for everything else."""
    return moved(stored, [{"was": before, "store": ".", "folder": "."}], now)


def rename_folder(settings: Settings, databases: dict[str, str], before: str, now: Path) -> int:
    """The same for the databases in use, when their files were carried to another place together with them."""
    return _relocate_each(settings, databases, [{"was": before, "store": ".", "folder": "."}], now)


def relocate(settings: Settings, databases: dict[str, str], manifest: dict[str, Any], files: Path) -> int:
    """Name the restored files in the restored databases. All of one database, or nothing and the restore fails."""
    places = sorted(checked_places(manifest).values(), key=lambda place: len(place["was"]), reverse=True)  # the innermost first
    return _relocate_each(settings, databases, places, files)


def _relocate_each(settings: Settings, databases: dict[str, str], places: list[dict[str, str]], files: Path) -> int:
    changed = 0
    for lane, name in databases.items():
        if lane == "proof" or not places:
            continue
        engine = create_engine(lane_settings(settings, name).database_url, connect_args={"connect_timeout": 5})
        try:
            with engine.begin() as connection:
                changed += _relocate(connection, places, files)
        except (SQLAlchemyError, OSError, ValueError):
            raise BackupError("RESTORE_PATHS_NOT_UPDATED") from None
        finally:
            engine.dispose()
    return changed


def settings_for(databases: dict[str, str], manifest: dict[str, Any], files: Path) -> dict[str, str]:
    """The settings that make an installation use what was restored."""
    chosen = {key: name for lane, name in databases.items() for key in SETTINGS_OF_LANES.get(lane, ())}
    for store, place in checked_places(manifest).items():
        chosen[SETTINGS_OF_STORES[store]] = str(_new_place(files, place))
    if (files / "owner-settings" / "settings.json").is_file():
        chosen["PADOS_SETTINGS_FILE"] = str(files / "owner-settings" / "settings.json")
    return chosen


def folders_elsewhere(settings: Settings, database: str, saved: dict[str, Path]) -> list[str]:
    """Project folders the owner keeps in other places: named, never copied."""
    engine = create_engine(lane_settings(settings, database).database_url, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            if not _exists(connection, "projects"):
                return []
            rows = connection.execute(text("SELECT DISTINCT root_path FROM projects WHERE root_path IS NOT NULL")).scalars().all()
    except SQLAlchemyError:
        raise BackupError("DATABASE_NOT_READABLE") from None
    finally:
        engine.dispose()
    roots = [str(path) for path in saved.values()]
    return sorted(str(row) for row in rows if not any(parsed(str(row)).is_relative_to(root) for root in roots))
