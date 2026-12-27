# SPDX-License-Identifier: AGPL-3.0-only
"""The backups in the owner's backup folder: list them, check one, and move one to cold storage.

Only names directly in ``PADOS_BACKUP_ROOT`` count, so no caller can point PADOS at another path. Creating and restoring
stay in the terminal (``pados backup``, ``pados restore``): both need PADOS stopped, and a passphrase typed there does
not pass through a browser.

A move to cold storage (``PADOS_COLD_STORAGE_ROOT``, for example a second disk) copies, reads the copy back, compares
every SHA-256, makes the copy durable, reads the original once more and only then deletes it. It is previewed first, and
the confirmation is the hash of that preview. Only names of the preview are deleted, and only while each is still the file that was
read. No system offers "delete this file if it is still the same" by name: a program that puts another file under the same name in
the instant between that last look and the deletion loses the new one. So no other program may write to a backup during the move. Backups are the only thing that
moves: evidence and research material stay where their records say they are.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.config import Settings, artifact_root
from pados.execution.context import canonical_hash
from pados.install import backup, backup_crypto, backup_encrypted
from pados.install.backup_errors import BackupError
from pados.install.backup_process import disk_code
from pados.install.home import installed_home
from pados.identity.private_folders import make_folder_as_private_as_possible, others_may_read
from pados.lifecycle import durable, held_tree
from pados.lifecycle.fswalk import FsPolicyError

_NAME = re.compile(r"^(?!\.)[\w.\- ]{1,120}(?<![. ])$")
_MAX_LISTED = 200
_BLOCK = 1024 * 1024
_verifying = threading.Lock()


def backup_root(settings: Settings) -> Path:
    if settings.backup_root:
        return Path(settings.backup_root).expanduser().resolve()
    return (installed_home() or artifact_root(settings).parent).resolve() / "backups"


def _files(path: Path) -> list[Path]:
    return [path] if path.is_file() else sorted(backup.files_of(path))


def _kind(path: Path) -> str | None:
    if backup.is_link(path):  # a junction too: it would lead out of the backup folder
        return None
    if path.is_file():
        return "ENCRYPTED" if backup_encrypted.is_encrypted(path) else None
    return "PLAIN" if path.is_dir() and (path / backup.MANIFEST).is_file() else None


def list_sets(root: Path) -> dict[str, Any]:
    """Newest first. Unfinished files are named so that the owner can delete them; PADOS does not."""
    try:
        present = sorted(root.iterdir()) if root.is_dir() else []
    except OSError:
        return {"status": "UNREADABLE", "sets": [], "unfinished": [], "truncated": False}
    rows, unfinished = [], []
    for path in present:
        if path.name.startswith(".") and path.name.endswith(backup_encrypted.PARTIAL):
            unfinished.append(path.name)
            continue
        kind = _kind(path) if _NAME.fullmatch(path.name) else None
        if kind is None:
            continue
        try:
            size, modified = sum(item.stat().st_size for item in _files(path)), path.stat().st_mtime
        except (OSError, BackupError):
            continue
        rows.append({"name": path.name, "kind": kind, "bytes": size,
                     "modified_at": datetime.fromtimestamp(modified, UTC).isoformat()})
    rows.sort(key=lambda row: str(row["modified_at"]), reverse=True)
    return {"status": "OK" if root.is_dir() else "MISSING", "sets": rows[:_MAX_LISTED], "unfinished": unfinished,
            "truncated": len(rows) > _MAX_LISTED}


def _set(root: Path, name: str) -> tuple[Path, str]:
    path = root / name
    kind = _kind(path) if _NAME.fullmatch(name) else None
    if kind is None:
        raise BackupError("BACKUP_NOT_FOUND")
    return path, kind


def verify_set(root: Path, name: str) -> dict[str, Any]:
    """Check one backup; it writes nothing. Without the key only the frame of an encrypted backup can be checked."""
    path, kind = _set(root, name)
    if not _verifying.acquire(blocking=False):
        raise BackupError("BACKUP_VERIFY_BUSY")
    try:
        if kind == "ENCRYPTED":
            with path.open("rb") as handle:
                if not backup_crypto.looks_complete(handle):
                    raise BackupError("BACKUP_DAMAGED_OR_INCOMPLETE")
            return {"name": name, "kind": kind, "result": "HEADER_READABLE", "content_checked": False}
        manifest = backup.verify(path)
        return {"name": name, "kind": kind, "result": "VERIFIED", "content_checked": True,
                "databases": len(manifest["databases"]), "files": len(manifest["files"])}
    except OSError as error:
        raise BackupError("BACKUP_UNREADABLE") from error
    finally:
        _verifying.release()


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_BLOCK):
            digest.update(block)
    return digest.hexdigest()


def _places(settings: Settings, name: str) -> tuple[Path, Path]:
    if not settings.cold_storage_root:
        raise BackupError("COLD_STORAGE_NOT_CONFIGURED")
    root, cold = backup_root(settings), Path(settings.cold_storage_root).expanduser().resolve()
    if cold.is_relative_to(root) or root.is_relative_to(cold):
        raise BackupError("COLD_STORAGE_OVERLAPS_BACKUPS")
    if not cold.is_dir():
        raise BackupError("COLD_STORAGE_UNREACHABLE")
    source, _ = _set(root, name)
    if os.path.lexists(cold / name):
        raise BackupError("BACKUP_DESTINATION_EXISTS")
    return source, cold / name


def _backup_of_the_way_back() -> set[Path]:
    """What ``pados update --rollback --with-backup`` and the recovery of an update will look for (packages/cli/lib/recovery.js)."""
    home = installed_home()
    if home is None:
        return set()
    try:
        current = json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))
        named = (current.get("backup"), (current.get("pending") or {}).get("backup"))
    except (OSError, ValueError, AttributeError):  # without the record there is no way back that needs it
        return set()
    return {Path(place).resolve() for place in named if isinstance(place, str) and place}


def _snapshot(source: Path) -> list[dict[str, Any]]:
    return [{"path": item.relative_to(source.parent).as_posix(), "bytes": item.stat().st_size, "sha256": _digest(item)}
            for item in _files(source)]


def _is_open_to_others(cold: Path) -> bool:
    """Whether a folder that PADOS makes in this place can be read by others. Only a look at such a folder tells, so an empty one is made
    and removed at once. Its name is the one of an unfinished copy: should the removal fail, doctor names it."""
    probe = cold / f".{secrets.token_hex(8)}{backup_encrypted.PARTIAL}"
    try:
        make_folder_as_private_as_possible(probe)
        try:
            return others_may_read(probe)
        finally:
            probe.rmdir()
    except OSError as error:
        raise BackupError(disk_code(error, "COLD_STORAGE_NOT_WRITTEN")) from error


def plan_move(settings: Settings, name: str) -> dict[str, Any]:
    """What a move would copy and then delete, and whether others may read the copy; it changes no file."""
    source, target = _places(settings, name)
    if source.resolve() in _backup_of_the_way_back():
        raise BackupError("BACKUP_OF_THE_WAY_BACK")
    verify_set(source.parent, name)
    files = _snapshot(source)
    is_open = source.is_dir() and _is_open_to_others(target.parent)  # an encrypted backup is one file that nobody can read
    body = {"name": name, "from": str(source), "to": str(target), "files": files, "others_may_read": is_open}
    return {**body, "bytes": sum(int(str(item["bytes"])) for item in files), "plan_hash": canonical_hash(body)}


def apply_move(settings: Settings, name: str, *, plan_hash: str) -> dict[str, Any]:
    source, _ = _places(settings, name)
    try:
        with backup_encrypted.exclusive(source):  # a passphrase must not change between the last check and the deletion
            plan = plan_move(settings, name)
            if not hmac.compare_digest(plan["plan_hash"].encode(), plan_hash.encode()):
                raise BackupError("STORAGE_PLAN_CHANGED")
            _copy(plan)
            kept = _delete_original(plan)
    except OSError as error:
        raise BackupError(disk_code(error, "COLD_STORAGE_NOT_WRITTEN")) from error
    result: dict[str, Any] = {"status": "MOVED", "name": name, "to": plan["to"], "bytes": plan["bytes"]}
    if Path(plan["to"]).is_dir() and others_may_read(Path(plan["to"])):
        result["others_may_read"] = True
    return result if kept is None else {**result, "status": "COPIED_ORIGINAL_KEPT", "reason": kept}


def _copy(plan: dict[str, Any]) -> None:
    """A verified copy under its real name. When this raises, cold storage has no new backup."""
    source, target = Path(plan["from"]), Path(plan["to"])
    staged = target.with_name(f".{target.name}{backup_encrypted.PARTIAL}")
    if os.path.lexists(staged):
        raise BackupError("COLD_STORAGE_LEFTOVER")  # an interrupted move; the original is still in the backup folder
    make_folder_as_private_as_possible(staged)  # a backup that is not encrypted can be read by whoever can open its folder
    try:
        if source.is_dir():
            make_folder_as_private_as_possible(staged / target.name)  # this one stays
            if others_may_read(staged / target.name) != plan["others_may_read"]:  # before the first byte
                raise BackupError("STORAGE_PLAN_CHANGED")
        for item in plan["files"]:
            copy = staged / item["path"]
            copy.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(copy):
                raise BackupError("COLD_STORAGE_NAMES_COLLIDE")
            shutil.copyfile(source.parent / item["path"], copy)
            with contextlib.suppress(OSError):  # a disk without rights, such as FAT; Windows takes them from the folder
                copy.chmod(0o600)
            _flush(copy)
            if _digest(copy) != item["sha256"]:
                raise BackupError("COLD_STORAGE_COPY_MISMATCH")
        if {path.relative_to(staged).as_posix() for path in _files(staged)} != {item["path"] for item in plan["files"]}:
            raise BackupError("COLD_STORAGE_NAMES_COLLIDE")  # the disk joined two folders, or changed a name
        try:
            durable.flush_tree(staged)
        except OSError as error:
            raise BackupError(disk_code(error, "COLD_STORAGE_CANNOT_CONFIRM")) from error
        if os.path.lexists(target):  # POSIX would replace a file of this name without a word
            raise BackupError("BACKUP_DESTINATION_EXISTS")
        (staged / target.name).rename(target)
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def _delete_original(plan: dict[str, Any]) -> str | None:
    """Delete the files of the plan that are still the same, or say why the original stays. From here on two good copies are the worst
    case: the copy is never taken back, because an original that changed may be the damaged one of the two."""
    source, target = Path(plan["from"]), Path(plan["to"])
    try:
        durable.flush_directory(target.parent)
    except OSError:
        return "COLD_STORAGE_NOT_DURABLE"
    try:
        known = held_tree.known_files(source)  # before they are read again: only the files that were checked are deleted
        if _snapshot(source) != plan["files"] or known.keys() != {item["path"] for item in plan["files"]} or _has_links(source):
            return "ORIGINAL_CHANGED"
    except (OSError, BackupError, FsPolicyError):
        return "ORIGINAL_CHANGED"
    try:
        if not held_tree.unlink_known(source.parent, known):
            return "ORIGINAL_NOT_DELETED"
        for directory, _, _ in os.walk(source, topdown=False):
            os.rmdir(directory)  # refuses when something appeared that nobody planned to delete
        durable.flush_directory(source.parent)
    except (OSError, FsPolicyError):
        return "ORIGINAL_NOT_DELETED" if os.path.lexists(source) else None
    return None


def _has_links(source: Path) -> bool:
    links: list[str] = []
    if source.is_dir():
        for _ in backup.files_of(source, links):
            pass
    return bool(links)


def _flush(path: Path) -> None:
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())
