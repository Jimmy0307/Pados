# SPDX-License-Identifier: AGPL-3.0-only
"""Create, verify and restore an encrypted backup: one file, readable only with the owner's key.

Dumps and stored files are streamed into the encryption, so creating a backup writes no plaintext. Until it is complete
the file has a ``.partial`` name; an interrupted run leaves at most such a file, which is encrypted and has no end.
Restore reads the whole file once to check it before it creates anything, and streams the dumps into PostgreSQL. The
restored databases and files are plaintext by purpose; ``backup_targets.load`` names the one other place.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

from pados.config import Settings
from pados.install import backup, backup_archive, backup_crypto, backup_targets
from pados.install.backup_crypto import KdfCost, Secret, Unlocked
from pados.install.backup_errors import BackupError
from pados.install.backup_process import Tools, disk_code

MANIFEST_ENTRY = "manifest"
PARTIAL = ".partial"
_MAX_MANIFEST = 512 * 1024 * 1024


def is_encrypted(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return backup_crypto.is_container(handle.read(len(backup_crypto.MAGIC)))
    except OSError:
        return False


@contextmanager
def _new_file(target: Path) -> Iterator[BinaryIO]:
    """A new owner-only file that gets its real name only when everything was written."""
    if os.path.lexists(target):
        raise BackupError("BACKUP_DESTINATION_EXISTS")
    partial = target.with_name(f".{target.name}.{secrets.token_hex(4)}{PARTIAL}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                yield handle
                handle.flush()
                os.fsync(handle.fileno())
            _publish(partial, target)
        finally:
            partial.unlink(missing_ok=True)
    except FileExistsError:
        raise BackupError("BACKUP_DESTINATION_EXISTS") from None
    except OSError as error:
        raise BackupError(disk_code(error, "BACKUP_NOT_WRITTEN")) from None


def _publish(partial: Path, target: Path) -> None:
    """Give the file its name without ever replacing another one."""
    if os.name != "nt":  # Windows refuses an existing name by itself
        try:
            os.link(partial, target)
            return
        except FileExistsError:
            raise
        except OSError:  # a file system without hard links, such as exFAT on a USB drive
            if os.path.lexists(target):
                raise FileExistsError from None
    partial.rename(target)


def create(settings: Settings, destination: Path, owner: Secret, *, recovery: Secret | None = None,
           tools: Tools | None = None, cost: KdfCost | None = None) -> dict[str, Any]:
    client, target = tools or Tools(), destination.resolve()
    stores, missing = backup.stores_of(settings)
    if any(target.is_relative_to(path) for path in stores.values()):
        raise BackupError("BACKUP_INSIDE_A_STORE")
    client.path("pg_dump")  # a missing program is reported before anything is written
    lanes, absent = backup.lanes_of(settings, backup.databases_of(settings))
    links = {name: list[str]() for name in stores}
    with _new_file(target) as handle:
        opened = backup_crypto.begin(handle, owner, recovery=recovery, cost=cost)
        writer = backup_crypto.ChunkWriter(handle, opened)
        databases = [_add_database(settings, client, writer, lane, name) for lane, name in lanes.items()]
        files = [_add_file(writer, f"files/{name}/{source.relative_to(store).as_posix()}", source)
                 for name, store in stores.items() for source in backup.files_of(store, links[name])]
        manifest = backup.manifest_of(settings, databases, files, links=links, missing=missing, absent=absent,
                                      encrypted=True)
        backup_archive.add(writer, MANIFEST_ENTRY, [json.dumps(manifest, sort_keys=True).encode("utf-8")])
        writer.finish()
    return {**backup.created(manifest, target), "recovery_key": recovery is not None}


def _add_database(settings: Settings, client: Tools, writer: backup_crypto.ChunkWriter, lane: str,
                  database: str) -> dict[str, Any]:
    revision = backup.revision_of(settings, database)
    dump = client.output(settings, "pg_dump", ["--dbname", database, "--format", "custom"])
    return {"lane": lane, "database": database, "revision": revision,
            **backup_archive.add(writer, f"{lane}.dump", dump)}


def _add_file(writer: backup_crypto.ChunkWriter, name: str, source: Path) -> dict[str, Any]:
    with source.open("rb") as handle:
        return backup_archive.add(writer, name, backup_archive.file_blocks(handle))


@contextmanager
def _open(source: Path, secret: Secret) -> Iterator[tuple[Unlocked, Iterator[backup_archive.Entry]]]:
    try:
        with source.open("rb") as handle:
            opened = backup_crypto.unlock(handle, secret)
            yield opened, backup_archive.entries(backup_crypto.chunks(handle, opened))
    except OSError as error:
        raise BackupError(disk_code(error, "BACKUP_NOT_READABLE")) from None


def _manifest(entry: backup_archive.Entry) -> dict[str, Any]:
    text = bytearray()
    for block in entry.blocks:
        text += block
        if len(text) > _MAX_MANIFEST:
            raise BackupError("BACKUP_MANIFEST_INVALID")
    try:
        return backup.checked_manifest(json.loads(text))
    except ValueError:
        raise BackupError("BACKUP_MANIFEST_INVALID") from None


def _digest(entry: backup_archive.Entry) -> str:
    digest = hashlib.sha256()
    for block in entry.blocks:
        digest.update(block)
    return digest.hexdigest()


def verify(source: Path, secret: Secret) -> dict[str, Any]:
    """Every chunk is authentic, the file is complete, and the content is exactly what the manifest lists."""
    found: dict[str, str] = {}
    manifest: dict[str, Any] | None = None
    with _open(source, secret) as (opened, entries):
        for entry in entries:
            if manifest is not None or entry.name in found:
                raise BackupError("BACKUP_CONTENT_MISMATCH")
            if entry.name == MANIFEST_ENTRY:
                manifest = _manifest(entry)
            else:
                found[entry.name] = _digest(entry)
    if manifest is None or found != backup.expected_digests(manifest):
        raise BackupError("BACKUP_CONTENT_MISMATCH")
    return {**manifest, "key_area": "OK" if opened.key_area_intact else "ONE_COPY_DAMAGED"}


def restore(settings: Settings, source: Path, secret: Secret, *, suffix: str, files_to: Path,
            tools: Tools | None = None) -> dict[str, Any]:
    """Restore into ``<database>_<suffix>`` and a new directory, like ``backup.restore``."""
    backup_targets.check_suffix(suffix)
    client, manifest = tools or Tools(), verify(source, secret)
    pending = {str(item["path"]): item for item in (*manifest["databases"], *manifest["files"])}
    with backup_targets.new_targets(settings, client, manifest, suffix=suffix, files_to=files_to) as targets:
        with _open(source, secret) as (_, entries):
            for entry in entries:
                if entry.name == MANIFEST_ENTRY:
                    continue
                item = pending.pop(entry.name, None)
                if item is None:  # the file was exchanged after it was verified
                    raise BackupError("BACKUP_CONTENT_MISMATCH")
                backup.restore_entry(settings, client, targets, item, entry.blocks)
        if pending:
            raise BackupError("BACKUP_CONTENT_MISMATCH")
    return backup.restored(manifest, targets)


def change_passphrase(source: Path, secret: Secret, new: Secret, *, cost: KdfCost | None = None) -> dict[str, Any]:
    """Wrap the same data key with a new passphrase. The content is not touched and a recovery key stays valid."""
    try:
        with source.open("r+b") as handle:
            opened = backup_crypto.unlock(handle, secret)
            backup_crypto.rekey(handle, opened, new, cost=cost)
            handle.seek(0)
            backup_crypto.unlock(handle, new)
    except OSError as error:
        raise BackupError(disk_code(error, "BACKUP_NOT_WRITTEN")) from None
    return {"status": "PASSPHRASE_CHANGED", "path": str(source.resolve()),
            "recovery_key": any(slot["kind"] == "recovery" for slot in opened.slots),
            "note": "Copies of this file made earlier still open with the old passphrase."}
