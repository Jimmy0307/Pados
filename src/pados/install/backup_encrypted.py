# SPDX-License-Identifier: AGPL-3.0-only
"""Create, verify and restore an encrypted backup: one file, readable only with the owner's key.

Dumps and stored files are streamed into the encryption, so creating a backup writes no plaintext. Until it is complete
the file has a ``.partial`` name; an interrupted run leaves at most such a file, which is encrypted and has no end.
Restore reads the whole file once to check it before it creates anything, and then streams the dumps into PostgreSQL
from the same open file with the same data key. That key belongs to this one backup and every chunk is bound to its
place, so a chunk that opens in the second pass is the one that was checked in the first. The restored databases and
files are plaintext by purpose; ``backup_targets.load`` names the one other place.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from pados.config import Settings
from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.install import backup, backup_archive, backup_crypto, backup_places, backup_targets
from pados.install.backup_crypto import KdfCost, Secret, Unlocked
from pados.install.backup_errors import BackupError
from pados.install.backup_process import Tools, disk_code

MANIFEST_ENTRY = "manifest"
PARTIAL = ".partial"
LOCK_SECONDS = 30.0
_MAX_MANIFEST = 512 * 1024 * 1024


def is_encrypted(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return backup_crypto.is_container(handle.read(len(backup_crypto.MAGIC)))
    except OSError:
        return False


@contextmanager
def _new_file(target: Path) -> Iterator[BinaryIO]:
    """A new file that gets its real name only when everything was written. Only on POSIX is it also owner-only; what
    protects it everywhere is the encryption."""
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
        except OSError:  # a file system without hard links, such as exFAT on a USB drive: take the name first
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            try:
                partial.replace(target)
            except OSError:
                target.unlink(missing_ok=True)  # the empty file above, not a backup
                raise
            return
    partial.rename(target)


def create(settings: Settings, destination: Path, owner: Secret, *, recovery: Secret | None = None,
           tools: Tools | None = None, cost: KdfCost | None = None) -> dict[str, Any]:
    client, target = tools or Tools(), destination.resolve()
    stores, missing = backup.stores_of(settings)
    if any(target.is_relative_to(path) for path in stores.values()):
        raise BackupError("BACKUP_INSIDE_A_STORE")
    client.path("pg_dump")  # a missing program is reported before anything is written
    lanes, absent = backup.lanes_of(settings, backup.databases_of(settings))
    links: dict[str, list[str]] = {}
    with _new_file(target) as handle:
        opened = backup_crypto.begin(handle, owner, recovery=recovery, cost=cost)
        writer = backup_crypto.ChunkWriter(handle, opened)
        databases = [_add_database(settings, client, writer, lane, name) for lane, name in lanes.items()]
        files = [_add_file(writer, name, source) for name, source in backup.saved_files(settings, stores, links)]
        manifest = backup.manifest_of(settings, databases, files, links=links, stores=stores, missing=missing, absent=absent,
                                      encrypted=True)
        listing = json.dumps(manifest, sort_keys=True).encode("utf-8")
        if len(listing) > _MAX_MANIFEST:  # nobody could open this backup again
            raise BackupError("BACKUP_TOO_MANY_FILES")
        backup_archive.add(writer, MANIFEST_ENTRY, [listing])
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
def exclusive(path: Path) -> Iterator[None]:
    """One program at a time changes or moves this backup. The empty ``.NAME.lock`` beside it stays."""
    try:
        with store_lock(path.with_name(f".{path.name}"), timeout=LOCK_SECONDS):
            yield
    except StoreLockTimeout:
        raise BackupError("BACKUP_BUSY") from None


@dataclass(frozen=True)
class _Opened:
    handle: BinaryIO
    unlocked: Unlocked
    content: int  # where the first chunk starts

    def entries(self) -> Iterator[backup_archive.Entry]:
        """All entries from the start, each time with the key that the first unlocking gave."""
        self.handle.seek(self.content)
        return backup_archive.entries(backup_crypto.chunks(self.handle, self.unlocked))


@contextmanager
def _open(source: Path, secret: Secret) -> Iterator[_Opened]:
    try:
        with source.open("rb") as handle:
            unlocked = backup_crypto.unlock(handle, secret)
            yield _Opened(handle, unlocked, handle.tell())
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
    with _open(source, secret) as opened:
        return _verified(opened)


def _verified(opened: _Opened) -> dict[str, Any]:
    found: dict[str, str] = {}
    manifest: dict[str, Any] | None = None
    for entry in opened.entries():
        if manifest is not None or entry.name in found:
            raise BackupError("BACKUP_CONTENT_MISMATCH")
        if entry.name == MANIFEST_ENTRY:
            manifest = _manifest(entry)
        else:
            found[entry.name] = _digest(entry)
    if manifest is None or found != backup.expected_digests(manifest):
        raise BackupError("BACKUP_CONTENT_MISMATCH")
    return {**manifest, "key_area": "OK" if opened.unlocked.key_area_intact else "ONE_COPY_DAMAGED"}


def restore(settings: Settings, source: Path, secret: Secret, *, suffix: str, files_to: Path,
            tools: Tools | None = None, to_activate: bool = False) -> dict[str, Any]:
    """Restore into ``<database>_<suffix>`` and a new directory, like ``backup.restore``."""
    backup_targets.check_suffix(suffix)
    client = tools or Tools()
    with _open(source, secret) as opened:
        manifest = _verified(opened)
        backup.check_use(manifest, to_activate=to_activate)
        pending = {str(item["path"]): item for item in (*manifest["databases"], *manifest["files"])}
        with backup_targets.new_targets(settings, client, manifest, suffix=suffix, files_to=files_to) as targets:
            for entry in opened.entries():
                if entry.name == MANIFEST_ENTRY:
                    continue
                item = pending.pop(entry.name, None)
                if item is None:
                    raise BackupError("BACKUP_CONTENT_MISMATCH")
                backup.restore_entry(settings, client, targets, item, entry.blocks)
            if pending:
                raise BackupError("BACKUP_CONTENT_MISMATCH")
            relocated = backup_places.relocate(settings, targets.databases, manifest, targets.directory)
    return backup.restored(manifest, targets, relocated)


def change_passphrase(source: Path, secret: Secret, new: Secret, *, cost: KdfCost | None = None) -> dict[str, Any]:
    """Wrap the same data key with a new passphrase. The content is not touched and a recovery key stays valid."""
    target = source.resolve()
    if not target.is_file():
        raise BackupError("BACKUP_NOT_WRITTEN")
    try:
        # Two changes at once could leave one key area of each: the lock covers everything from unlocking to the check.
        with exclusive(target), target.open("r+b") as handle:
            opened = backup_crypto.unlock(handle, secret)
            backup_crypto.rekey(handle, opened, new, cost=cost)
            handle.seek(0)
            backup_crypto.unlock(handle, new)
    except OSError as error:
        raise BackupError(disk_code(error, "BACKUP_NOT_WRITTEN")) from None
    return {"status": "PASSPHRASE_CHANGED", "path": str(target),
            "recovery_key": any(slot["kind"] == "recovery" for slot in opened.slots),
            "note": "Copies of this file made earlier still open with the old passphrase."}
