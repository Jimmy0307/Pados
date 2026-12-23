# SPDX-License-Identifier: AGPL-3.0-only
"""Backup sets: every PADOS database plus the file stores its rows point to, with a SHA-256 manifest.

Stop PADOS first: the databases and files are read one after the other, so a change in between could leave a set whose
parts do not match. Whatever is left out (links, stores that do not exist, project workspaces) is named in the manifest
and in the result. ``restore`` writes into NEW databases and a NEW directory and never replaces an
existing one; switching PADOS to them is a separate configuration change by the operator. A set is not encrypted: it
holds the same private data as the installation and belongs on storage protected like it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, artifact_root, lane_settings
from pados.install.database import app_root

MANIFEST = "backup-manifest.json"
SEAL = "backup-manifest.sha256"  # the manifest's own digest, so an edited manifest is noticed
SCHEMA = "pados.backup-set.v1"
_SUFFIX = re.compile(r"^[a-z0-9_]{1,24}$")
_LANE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_TIMEOUT = 3600
_TRANSACTION_TIMEOUT_SINCE = 170000  # server_version_num of the first server that knows the parameter
_TRANSACTION_TIMEOUT = b"\nSET transaction_timeout = 0;"
_SCRIPT_HEADER_BYTES = 4096


class BackupError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Tools:
    """The PostgreSQL client programs; their major version must not be older than the server's."""

    directory: str | None = None

    def path(self, name: str) -> str:
        found = shutil.which(name, path=self.directory) if self.directory else shutil.which(name)
        if found is None:
            raise BackupError("POSTGRES_CLIENT_TOOLS_NOT_FOUND")
        return found

    def run(self, settings: Settings, name: str, arguments: Sequence[str]) -> str:
        argv = [self.path(name), "--host", settings.db_host, "--port", str(settings.db_port),
                "--username", settings.db_user, "--no-password", *arguments]
        # Only a configured password is handed over; the built-in development default is never tried.
        secret = {"PGPASSWORD": settings.db_password} if "db_password" in settings.model_fields_set else {}
        try:
            done = subprocess.run(argv, env={**os.environ, **secret}, capture_output=True,
                                  text=True, errors="replace", check=False, timeout=_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            raise BackupError(f"{name.upper()}_FAILED") from None
        if done.returncode != 0:
            raise BackupError(f"{name.upper()}_FAILED")
        return done.stdout


def _lanes(settings: Settings, present: frozenset[str]) -> tuple[dict[str, str], list[str]]:
    """The databases to save, each once, and the unconfigured default that does not exist here."""
    lanes = {"operational": settings.operational_database_name, "corpus": settings.corpus_database_name}
    if settings.product_database_name:
        lanes["proof"] = settings.product_database_name
    if settings.db_name not in lanes.values():
        if settings.db_name not in present and "db_name" not in settings.model_fields_set:
            return lanes, [settings.db_name]
        lanes["default"] = settings.db_name
    return lanes, []


def _databases(settings: Settings) -> frozenset[str]:
    engine = create_engine(lane_settings(settings, "postgres").database_url, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            return frozenset(connection.execute(text("select datname from pg_database")).scalars())
    except SQLAlchemyError:
        raise BackupError("DATABASE_NOT_READABLE") from None
    finally:
        engine.dispose()


def _stores(settings: Settings) -> tuple[dict[str, Path], list[str]]:
    """The file stores that exist, without one nested in another, and the names of those that do not."""
    candidates = {"artifacts": artifact_root(settings)}
    if settings.product_object_root:
        candidates["product-objects"] = Path(settings.product_object_root).resolve()
    # The rules of pados.corpus.configuration and pados.corpus.operator_config.
    corpus = os.environ.get("PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT")
    default = app_root() / "runtime" / "artifacts"
    candidates |= {"corpus-objects": (app_root() / corpus).resolve()} if corpus else {
        "corpus-objects": default / "p6_15_corpus_runtime", "corpus-operator": default / "p6_15_operator"}
    staging = os.environ.get("PADOS_CORPUS_APPROVED_STAGING_ROOT")
    if staging:
        candidates["corpus-staging"] = (app_root() / staging).resolve()
    present = {name: path for name, path in candidates.items() if path.is_dir()}
    kept: dict[str, Path] = {}
    for name, path in sorted(present.items(), key=lambda item: len(item[1].parts)):
        if not any(path.is_relative_to(other) for other in kept.values()):
            kept[name] = path
    return kept, sorted(set(candidates) - set(present))


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _unreadable(error: OSError) -> None:
    raise BackupError("BACKUP_DIRECTORY_UNREADABLE") from error


def _files(root: Path, links: list[str] | None = None) -> Iterator[Path]:
    """Every regular file. Links are not followed; they are added to ``links``."""
    for directory, names, files in os.walk(root, followlinks=False, onerror=_unreadable):
        here = Path(directory)
        linked = {name for name in (*names, *files) if _is_link(here / name)}
        if links is not None:
            links.extend((here / name).relative_to(root).as_posix() for name in sorted(linked))
        names[:] = sorted(set(names) - linked)
        yield from (here / name for name in sorted(set(files) - linked))


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _entry(root: Path, path: Path) -> dict[str, Any]:
    return {"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size, "sha256": _digest(path)}


def _revision(settings: Settings, database: str) -> list[str]:
    engine = create_engine(lane_settings(settings, database).database_url, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            return sorted(str(row) for row in connection.execute(text("select version_num from alembic_version")).scalars())
    except SQLAlchemyError:
        raise BackupError("DATABASE_NOT_READABLE") from None
    finally:
        engine.dispose()


def create(settings: Settings, destination: Path, *, tools: Tools | None = None) -> dict[str, Any]:
    """Write a new backup set. An interrupted set has no manifest and is refused by ``verify``."""
    client, root = tools or Tools(), destination.resolve()
    stores, missing = _stores(settings)
    if any(root.is_relative_to(path) for path in stores.values()):
        raise BackupError("BACKUP_INSIDE_A_STORE")
    try:
        root.mkdir(parents=True, mode=0o700)
    except FileExistsError:
        raise BackupError("BACKUP_DESTINATION_EXISTS") from None
    databases = []
    lanes, absent = _lanes(settings, _databases(settings))
    for lane, database in lanes.items():
        dump = root / f"{lane}.dump"
        revision = _revision(settings, database)
        client.run(settings, "pg_dump", ["--dbname", database, "--format", "custom", "--file", str(dump)])
        databases.append({"lane": lane, "database": database, "revision": revision, **_entry(root, dump)})
    files, links = [], {name: list[str]() for name in stores}
    for name, store in stores.items():
        for source in _files(store, links[name]):
            target = root / "files" / name / source.relative_to(store)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            files.append(_entry(root, target))
    left_out = {"links": {name: found for name, found in links.items() if found}, "missing_stores": missing,
                "missing_databases": absent,
                "project_workspaces": [settings.product_workspace_root] if settings.product_workspace_root else []}
    manifest = {"schema": SCHEMA, "created_at": datetime.now(UTC).isoformat(), "encrypted": False, "left_out": left_out,
                "databases": databases, "stores": sorted(stores), "files": files}
    (root / MANIFEST).write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    (root / SEAL).write_text(_digest(root / MANIFEST), encoding="ascii")
    return {"status": "CREATED", "path": str(root), "manifest_sha256": _digest(root / MANIFEST), "left_out": left_out,
            "databases": [item["lane"] for item in databases], "files": len(files),
            "bytes": sum(int(item["bytes"]) for item in (*databases, *files))}


def _safe(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative)
    if parts.is_absolute() or ".." in parts.parts or "\\" in relative or ":" in relative:
        raise BackupError("BACKUP_MANIFEST_INVALID")
    return root.joinpath(*parts.parts)


def verify(source: Path) -> dict[str, Any]:
    """Every file of the set is present and unchanged, and nothing was added."""
    root = source.resolve()
    try:
        if (root / SEAL).read_text(encoding="ascii") != _digest(root / MANIFEST):
            raise BackupError("BACKUP_CONTENT_MISMATCH")
        manifest: dict[str, Any] = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        if manifest["schema"] != SCHEMA:
            raise ValueError
        entries = [*manifest["databases"], *manifest["files"]]
        expected = {str(item["path"]): str(item["sha256"]) for item in entries}
        if not all(_LANE.fullmatch(str(item["lane"])) and _LANE.fullmatch(str(item["database"]))
                   for item in manifest["databases"]):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise BackupError("BACKUP_MANIFEST_INVALID") from None
    for relative, digest in expected.items():
        path = _safe(root, relative)
        if not path.is_file() or _is_link(path) or _digest(path) != digest:
            raise BackupError("BACKUP_CONTENT_MISMATCH")
    if {path.relative_to(root).as_posix() for path in _files(root)} != {*expected, MANIFEST, SEAL}:
        raise BackupError("BACKUP_CONTENT_MISMATCH")
    return manifest


def restore(settings: Settings, source: Path, *, suffix: str, files_to: Path, tools: Tools | None = None) -> dict[str, Any]:
    """Restore a verified set into ``<database>_<suffix>`` and a new directory. Existing data is never touched."""
    if not _SUFFIX.fullmatch(suffix):
        raise BackupError("RESTORE_SUFFIX_INVALID")
    client, manifest, root, target = tools or Tools(), verify(source), source.resolve(), files_to.resolve()
    names = {str(item["lane"]): f"{item['database']}_{suffix}" for item in manifest["databases"]}
    if any(not _LANE.fullmatch(name) for name in names.values()):
        raise BackupError("RESTORE_DATABASE_NAME_INVALID")
    if target.exists():
        raise BackupError("RESTORE_DIRECTORY_EXISTS")
    if _server_version(settings, "postgres") < _TRANSACTION_TIMEOUT_SINCE:
        client.path("psql")  # needed by _load; missing tools are reported before anything is created
    _create_databases(settings, list(names.values()))
    for item in manifest["databases"]:
        name = names[str(item["lane"])]
        _load(client, settings, name, _safe(root, str(item["path"])))
        if _revision(settings, name) != item["revision"]:
            raise BackupError("RESTORE_REVISION_MISMATCH")
    target.mkdir(parents=True, mode=0o700)
    for item in manifest["files"]:
        copy = _safe(target, str(item["path"]).removeprefix("files/"))
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_safe(root, str(item["path"])), copy)
        if _digest(copy) != item["sha256"]:
            raise BackupError("BACKUP_CONTENT_MISMATCH")
    return {"status": "RESTORED", "databases": names, "files_to": str(target), "files": len(manifest["files"]),
            "next": "Point the PADOS_*_DATABASE_NAME and store settings at these, then run: pados doctor"}


def _load(client: Tools, settings: Settings, database: str, dump: Path) -> None:
    """Load one dump. Client programs from 17 on always send ``SET transaction_timeout``, which an older server refuses.

    For such a server the dump becomes an SQL script, that one line becomes a comment, and psql runs the script in one
    transaction. The script holds the same data as the dump, so it lives in an owner-only directory and is removed."""
    options = ["--no-owner", "--no-privileges"]
    if _server_version(settings, database) >= _TRANSACTION_TIMEOUT_SINCE:
        client.run(settings, "pg_restore", ["--dbname", database, *options, "--exit-on-error", str(dump)])
        return
    with tempfile.TemporaryDirectory(prefix="pados-restore-") as private:
        script = Path(private) / "restore.sql"
        client.run(settings, "pg_restore", [*options, "--file", str(script), str(dump)])
        with script.open("r+b") as file:
            header = file.read(_SCRIPT_HEADER_BYTES).partition(b"\nSELECT ")[0]  # the settings; no data comes before it
            position = header.find(_TRANSACTION_TIMEOUT)
            if position >= 0:
                file.seek(position + 1)
                file.write(b"--" + b" " * (len(_TRANSACTION_TIMEOUT) - 3))
        client.run(settings, "psql", ["--dbname", database, "--no-psqlrc", "--quiet", "--single-transaction",
                                      "--set", "ON_ERROR_STOP=1", "--file", str(script)])


def _server_version(settings: Settings, database: str) -> int:
    engine = create_engine(lane_settings(settings, database).database_url, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            return int(connection.execute(text("show server_version_num")).scalar_one())
    except SQLAlchemyError:
        raise BackupError("DATABASE_NOT_READABLE") from None
    finally:
        engine.dispose()


def _create_databases(settings: Settings, names: list[str]) -> None:
    engine = create_engine(lane_settings(settings, "postgres").database_url, isolation_level="AUTOCOMMIT",
                           connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            present = set(connection.execute(text("select datname from pg_database")).scalars())
            if present & set(names):
                raise BackupError("RESTORE_DATABASE_EXISTS")
            for name in names:  # names match _LANE: no quoting can be escaped
                connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE template0'))
    except SQLAlchemyError:
        raise BackupError("RESTORE_DATABASE_NOT_CREATED") from None
    finally:
        engine.dispose()
