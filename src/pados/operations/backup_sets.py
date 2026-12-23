# SPDX-License-Identifier: AGPL-3.0-only
"""The backups in the owner's backup folder: list them, check one, and move one to cold storage.

Only names directly in ``PADOS_BACKUP_ROOT`` count, so no caller can point PADOS at another path. Creating and restoring
stay in the terminal (``pados backup``, ``pados restore``): both need PADOS stopped, and a passphrase typed there does
not pass through a browser.

A move to cold storage (``PADOS_COLD_STORAGE_ROOT``, for example a second disk) copies, reads the copy back, compares
every SHA-256 and only then deletes the original. It is previewed first, and the confirmation is the hash of that
preview. Backups are the only thing that moves: evidence and research material stay where their records say they are.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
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

_NAME = re.compile(r"^(?!\.)[\w.\- ]{1,120}(?<![. ])$")
_MAX_LISTED = 200
_BLOCK = 1024 * 1024
_verifying = threading.Lock()


def backup_root(settings: Settings) -> Path:
    if settings.backup_root:
        return Path(settings.backup_root).expanduser().resolve()
    home = os.environ.get("PADOS_HOME", "").strip()
    return (Path(home) if home else artifact_root(settings).parent).resolve() / "backups"


def _files(path: Path) -> list[Path]:
    return [path] if path.is_file() else sorted(backup.files_of(path))


def _kind(path: Path) -> str | None:
    if path.is_symlink():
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


def plan_move(settings: Settings, name: str) -> dict[str, Any]:
    """What a move would copy and then delete; it changes nothing."""
    source, target = _places(settings, name)
    verify_set(source.parent, name)
    base = source.parent
    files = [{"path": item.relative_to(base).as_posix(), "bytes": item.stat().st_size, "sha256": _digest(item)}
             for item in _files(source)]
    body = {"name": name, "from": str(source), "to": str(target), "files": files}
    return {**body, "bytes": sum(int(str(item["bytes"])) for item in files), "plan_hash": canonical_hash(body)}


def apply_move(settings: Settings, name: str, *, plan_hash: str) -> dict[str, Any]:
    plan = plan_move(settings, name)
    if not hmac.compare_digest(plan["plan_hash"].encode(), plan_hash.encode()):
        raise BackupError("STORAGE_PLAN_CHANGED")
    source, target = Path(plan["from"]), Path(plan["to"])
    staged = target.with_name(f".{target.name}{backup_encrypted.PARTIAL}")
    if os.path.lexists(staged):
        raise BackupError("COLD_STORAGE_LEFTOVER")  # an interrupted move; the original is still in the backup folder
    try:
        for item in plan["files"]:
            copy = staged / item["path"]
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source.parent / item["path"], copy)
            _flush(copy)
            if _digest(copy) != item["sha256"]:
                raise BackupError("COLD_STORAGE_COPY_MISMATCH")
        (staged / name).rename(target)
    except OSError as error:
        raise BackupError(disk_code(error, "COLD_STORAGE_NOT_WRITTEN")) from error
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    # The verified copy is in place, so the original may go; a file that cannot be deleted leaves two good copies.
    try:
        shutil.rmtree(source) if source.is_dir() else source.unlink()
    except OSError:
        return {"status": "COPIED_ORIGINAL_KEPT", "name": name, "to": str(target), "bytes": plan["bytes"]}
    return {"status": "MOVED", "name": name, "to": str(target), "bytes": plan["bytes"]}


def _flush(path: Path) -> None:
    with path.open("rb+") as handle:
        os.fsync(handle.fileno())
