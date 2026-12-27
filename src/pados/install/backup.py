# SPDX-License-Identifier: AGPL-3.0-only
"""Backup sets: every PADOS database, the file stores its rows point to and the owner's saved settings, with a SHA-256
manifest.

Stop PADOS first: the databases and files are read one after the other, so a change in between could leave a set whose
parts do not match. Whatever is left out (links, stores that do not exist, project workspaces) is named in the manifest
and in the result. ``restore`` writes into NEW databases and a NEW directory and never replaces an
existing one; switching PADOS to them is a separate configuration change by the operator.

This module writes a set as a directory that is NOT encrypted: it holds the same private data as the installation and
belongs on storage protected like it. ``backup_encrypted`` writes the same content as one encrypted file.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import IO, Any

from pados.config import Settings, artifact_root
from pados.identity.private_folders import make_private_folder
from pados.install import backup_places, backup_targets
from pados.install.backup_errors import BackupError
from pados.install.backup_process import Tools, disk_code
from pados.install.database import app_root

__all__ = ["BackupError", "Tools", "create", "restore", "verify"]

MANIFEST = "backup-manifest.json"
SEAL = "backup-manifest.sha256"  # the manifest's own digest, so an edited manifest is noticed
SCHEMA = "pados.backup-set.v1"
_LANE = backup_targets.NAME
OWNER_SETTINGS = ("owner-settings", "settings.json")  # store and file name in the set
_WINDOWS = os.name == "nt"


def lanes_of(settings: Settings, present: frozenset[str]) -> tuple[dict[str, str], list[str]]:
    """The databases to save, each once, and the unconfigured default that does not exist here."""
    lanes = {"operational": settings.operational_database_name, "corpus": settings.corpus_database_name}
    if settings.product_database_name:
        lanes["proof"] = settings.product_database_name
    absent = []
    if settings.db_name not in lanes.values():
        if settings.db_name not in present and "db_name" not in settings.model_fields_set:
            absent = [settings.db_name]
        else:
            lanes["default"] = settings.db_name
    if not all(_LANE.fullmatch(name) for name in lanes.values()):  # restore would refuse the finished backup
        raise BackupError("BACKUP_DATABASE_NAME_NOT_SUPPORTED")
    return lanes, absent


def databases_of(settings: Settings) -> frozenset[str]:
    return frozenset(backup_targets.query(settings, "postgres", "select datname from pg_database"))


def candidates_of(settings: Settings) -> dict[str, Path]:
    """Every configured file store, whether it exists or not."""
    candidates = {"artifacts": artifact_root(settings)}
    if settings.product_workspace_root:
        candidates["projects"] = Path(settings.product_workspace_root).expanduser().resolve()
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
    extensions = Path(settings.extensions_dir).expanduser().resolve()
    if extensions.is_dir():  # made by the first MCP server, client or skill. It holds digests of tokens, never a token
        candidates["extensions"] = extensions
    return candidates


def stores_of(settings: Settings) -> tuple[dict[str, Path], list[str]]:
    """The file stores that exist, without one nested in another, and the names of those that do not."""
    candidates = candidates_of(settings)
    present = {name: path for name, path in candidates.items() if path.is_dir()}
    kept: dict[str, Path] = {}
    for name, path in sorted(present.items(), key=lambda item: len(item[1].parts)):
        if not any(path.is_relative_to(other) for other in kept.values()):
            kept[name] = path
    backup_places.places_of(present, kept)  # a folder that cannot be restored is reported before anything is written
    return kept, sorted(set(candidates) - set(present))


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _unreadable(error: OSError) -> None:
    raise BackupError("BACKUP_DIRECTORY_UNREADABLE") from error


def files_of(root: Path, links: list[str] | None = None) -> Iterator[Path]:
    """Every regular file. Links are not followed; they are added to ``links``."""
    for directory, names, files in os.walk(root, followlinks=False, onerror=_unreadable):
        here = Path(directory)
        linked = {name for name in (*names, *files) if is_link(here / name)}
        if links is not None:
            links.extend((here / name).relative_to(root).as_posix() for name in sorted(linked))
        names[:] = sorted(set(names) - linked)
        yield from (here / name for name in sorted(set(files) - linked))


def saved_files(settings: Settings, stores: dict[str, Path], links: dict[str, list[str]]) -> Iterator[tuple[str, Path]]:
    """Every file to save, with its name in the set. ``links`` gets one entry for each store that is in the set.

    The owner's settings file is one file beside private ones, so it is saved alone and not as a directory. It holds
    no secret, because ``pados.owner_settings`` accepts only a closed list of keys."""
    for name, store in stores.items():
        links[name] = []
        for source in files_of(store, links[name]):
            yield f"files/{name}/{source.relative_to(store).as_posix()}", source
    owner = Path(settings.settings_file).expanduser()
    if is_link(owner):
        links[OWNER_SETTINGS[0]] = [OWNER_SETTINGS[1]]  # named as left out, like every other link
    elif owner.is_file():  # without the file nothing was saved: every setting has its default
        links[OWNER_SETTINGS[0]] = []
        yield "files/" + "/".join(OWNER_SETTINGS), owner


def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _entry(root: Path, path: Path) -> dict[str, Any]:
    return {"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size, "sha256": _digest(path)}


def revision_of(settings: Settings, database: str) -> list[str]:
    return sorted(map(str, backup_targets.query(settings, database, "select version_num from alembic_version")))


def manifest_of(settings: Settings, databases: list[dict[str, Any]], files: list[dict[str, Any]], *,
                links: dict[str, list[str]], stores: dict[str, Path], missing: list[str], absent: list[str],
                encrypted: bool) -> dict[str, Any]:
    left_out = {"links": {name: found for name, found in links.items() if found}, "missing_stores": missing,
                "missing_databases": absent,
                "project_folders": backup_places.folders_elsewhere(settings, settings.operational_database_name, stores)}
    return checked_manifest({  # a backup its own reader refuses must never be called created
        "schema": SCHEMA, "created_at": datetime.now(UTC).isoformat(), "encrypted": encrypted, "left_out": left_out,
        "places": backup_places.places_of(candidates_of(settings), stores), "databases": databases, "stores": sorted(links),
        "files": files})


def created(manifest: dict[str, Any], path: Path) -> dict[str, Any]:
    databases, files = manifest["databases"], manifest["files"]
    return {"status": "CREATED", "path": str(path), "encrypted": manifest["encrypted"], "left_out": manifest["left_out"],
            "databases": [item["lane"] for item in databases], "files": len(files),
            "bytes": sum(int(item["bytes"]) for item in (*databases, *files))}


def create(settings: Settings, destination: Path, *, tools: Tools | None = None,
           lanes: frozenset[str] | None = None) -> dict[str, Any]:
    """Write a new backup set. ``lanes`` limits it to databases that have a schema (``pados.install.update_safety``). A killed run leaves a directory without a manifest, which ``verify`` refuses."""
    client, root = tools or Tools(), destination.resolve()
    stores, missing = stores_of(settings)
    if any(root.is_relative_to(path) for path in stores.values()):
        raise BackupError("BACKUP_INSIDE_A_STORE")
    try:
        make_private_folder(root, parents=True)
    except FileExistsError:
        raise BackupError("BACKUP_DESTINATION_EXISTS") from None
    except OSError as error:
        raise BackupError(disk_code(error, "BACKUP_NOT_WRITTEN")) from None
    try:
        return _write_set(settings, client, root, stores, missing, lanes)
    except BaseException as error:
        shutil.rmtree(root, ignore_errors=True)  # this run created it; half a set is of no use to anyone
        if isinstance(error, OSError):
            raise BackupError(disk_code(error, "BACKUP_NOT_WRITTEN")) from None
        raise


def _write_set(settings: Settings, client: Tools, root: Path, stores: dict[str, Path],
               missing: list[str], only: frozenset[str] | None) -> dict[str, Any]:
    databases = []
    lanes, absent = lanes_of(settings, databases_of(settings))
    lanes = {lane: name for lane, name in lanes.items() if only is None or lane in only}
    for lane, database in lanes.items():
        dump = root / f"{lane}.dump"
        revision = revision_of(settings, database)
        # Through a pipe: on Windows pg_dump cannot open a file in a folder whose name the code page lacks.
        with dump.open("xb") as file:
            for block in client.output(settings, "pg_dump", ["--dbname", database, "--format", "custom"]):
                file.write(block)
            file.flush()
            os.fsync(file.fileno())  # as pg_dump does for a file of its own. The copied files are not: ``verify`` finds what a power failure took
        databases.append({"lane": lane, "database": database, "revision": revision, **_entry(root, dump)})
    files, links = [], dict[str, list[str]]()
    for name, source in saved_files(settings, stores, links):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        files.append(_entry(root, target))
    manifest = manifest_of(settings, databases, files, links=links, stores=stores, missing=missing,
                           absent=absent, encrypted=False)
    (root / MANIFEST).write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    (root / SEAL).write_text(_digest(root / MANIFEST), encoding="ascii")
    return {**created(manifest, root), "manifest_sha256": _digest(root / MANIFEST)}


def _safe(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative)
    if parts.is_absolute() or ".." in parts.parts:
        raise BackupError("BACKUP_MANIFEST_INVALID")
    if _WINDOWS and ("\\" in relative or ":" in relative):  # ordinary characters elsewhere, a path or a stream here
        raise BackupError("BACKUP_NAME_NOT_ALLOWED_ON_WINDOWS")
    return root.joinpath(*parts.parts)


def checked_manifest(document: Any) -> dict[str, Any]:
    """The manifest when its shape and names are safe to use."""
    try:
        manifest: dict[str, Any] = document
        if manifest["schema"] != SCHEMA:
            raise ValueError
        for item in (*manifest["databases"], *manifest["files"]):
            _safe(Path(), str(item["path"]))
        if not all(_LANE.fullmatch(str(item["lane"])) and _LANE.fullmatch(str(item["database"]))
                   for item in manifest["databases"]):
            raise ValueError
        expected_digests(manifest)
        backup_places.checked_places(manifest)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise BackupError("BACKUP_MANIFEST_INVALID") from None
    return manifest


def expected_digests(manifest: dict[str, Any]) -> dict[str, str]:
    return {str(item["path"]): str(item["sha256"]) for item in (*manifest["databases"], *manifest["files"])}


def verify(source: Path) -> dict[str, Any]:
    """Every file of the set is present and unchanged, and nothing was added."""
    root = source.resolve()
    try:
        if (root / SEAL).read_text(encoding="ascii") != _digest(root / MANIFEST):
            raise BackupError("BACKUP_CONTENT_MISMATCH")
        manifest = checked_manifest(json.loads((root / MANIFEST).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        raise BackupError("BACKUP_MANIFEST_INVALID") from None
    expected = expected_digests(manifest)
    for relative, digest in expected.items():
        path = _safe(root, relative)
        if not path.is_file() or is_link(path) or _digest(path) != digest:
            raise BackupError("BACKUP_CONTENT_MISMATCH")
    if {path.relative_to(root).as_posix() for path in files_of(root)} != {*expected, MANIFEST, SEAL}:
        raise BackupError("BACKUP_CONTENT_MISMATCH")
    return manifest


def check_use(manifest: dict[str, Any], *, to_activate: bool) -> None:
    """Before anything is made: a copy that would go on working in the original files is not put to use."""
    if to_activate and backup_places.stores_without_a_place(manifest):
        raise BackupError("BACKUP_WITHOUT_PLACES")


def restore(settings: Settings, source: Path, *, suffix: str, files_to: Path, tools: Tools | None = None,
            to_activate: bool = False) -> dict[str, Any]:
    """Restore a verified set into ``<database>_<suffix>`` and a new directory. Existing data is never touched.

    A dump is SQL that runs with the rights of the database account, so a dump that changed after ``verify`` must not
    run at all. Its bytes are therefore copied into the new directory and checked there; a changed file is found after
    it was written, and goes away with that directory."""
    backup_targets.check_suffix(suffix)
    client, manifest, root = tools or Tools(), verify(source), source.resolve()
    check_use(manifest, to_activate=to_activate)
    with backup_targets.new_targets(settings, client, manifest, suffix=suffix, files_to=files_to) as targets:
        for item in (*manifest["databases"], *manifest["files"]):
            if "lane" in item:
                restore_dump(settings, client, targets, item, root)
            else:
                with _safe(root, str(item["path"])).open("rb") as handle:
                    restore_entry(settings, client, targets, item, _blocks(handle))
        relocated = backup_places.relocate(settings, targets.databases, manifest, targets.directory)
    return restored(manifest, targets, relocated)


def restore_dump(settings: Settings, client: Tools, targets: backup_targets.Targets, item: dict[str, Any], root: Path) -> None:
    """One database of the readable set in ``root``. PostgreSQL gets a copy that was checked, never the file itself."""
    with _safe(root, str(item["path"])).open("rb") as handle, \
            _checked_copy(handle, str(item["sha256"]), targets.directory) as copy:
        restore_entry(settings, client, targets, item, _blocks(copy))


def _blocks(handle: IO[bytes]) -> Iterator[bytes]:
    return iter(lambda: handle.read(1024 * 1024), b"")


@contextmanager
def _checked_copy(source: IO[bytes], expected: str, directory: Path) -> Iterator[IO[bytes]]:
    """A nameless copy in the owner's new directory, given out only when it has the expected digest."""
    checked = _Checked(_blocks(source))
    try:
        copy = tempfile.TemporaryFile(dir=directory)
    except OSError as error:
        raise BackupError(disk_code(error, "RESTORE_NOT_WRITTEN")) from None
    with copy:
        try:
            copy.writelines(checked)
            copy.seek(0)
        except OSError as error:
            raise BackupError(disk_code(error, "RESTORE_NOT_WRITTEN")) from None
        if checked.digest() != expected:
            raise BackupError("BACKUP_CONTENT_MISMATCH")
        yield copy


def _make_directories(root: Path, directory: Path) -> None:
    """The directories from ``root`` down to ``directory``, one by one, so that a link among them is not followed."""
    here = root
    for part in directory.relative_to(root).parts:
        here /= part
        here.mkdir(exist_ok=True)
        if is_link(here):
            raise BackupError("RESTORE_NOT_WRITTEN")


def restore_entry(settings: Settings, client: Tools, targets: backup_targets.Targets, item: dict[str, Any],
                  blocks: Iterable[bytes]) -> None:
    """Restore one database or file, and check that what was used is what the manifest names."""
    checked = _Checked(blocks)
    if "lane" in item:
        name = targets.databases[str(item["lane"])]
        backup_targets.load(client, settings, name, checked)
        if revision_of(settings, name) != item["revision"]:
            raise BackupError("RESTORE_REVISION_MISMATCH")
    else:
        copy = _safe(targets.directory, str(item["path"]).removeprefix("files/"))
        try:
            _make_directories(targets.directory, copy.parent)
            with copy.open("xb") as handle:
                handle.writelines(checked)
        except OSError as error:
            raise BackupError(disk_code(error, "RESTORE_NOT_WRITTEN")) from None
    if checked.digest() != item["sha256"]:
        raise BackupError("BACKUP_CONTENT_MISMATCH")


def restored(manifest: dict[str, Any], targets: backup_targets.Targets, relocated: int) -> dict[str, Any]:
    return {"status": "RESTORED", "databases": targets.databases, "files_to": str(targets.directory),
            "files": len(manifest["files"]),
            "paths_updated": relocated,
            "settings": backup_places.settings_for(targets.databases, manifest, targets.directory),
            "next": "Put the lines under settings into config/pados.env (a checkout: .env), then run: pados doctor"}


class _Checked:
    """Passes blocks on and remembers their digest."""

    def __init__(self, blocks: Iterable[bytes]) -> None:
        self._blocks, self._hash = iter(blocks), hashlib.sha256()

    def __iter__(self) -> Iterator[bytes]:
        for block in self._blocks:
            self._hash.update(block)
            yield block

    def digest(self) -> str:
        for _ in self:  # whatever the reader left
            pass
        return self._hash.hexdigest()
