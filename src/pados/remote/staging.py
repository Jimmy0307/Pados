# SPDX-License-Identifier: AGPL-3.0-only
"""Remote file staging and bulk-transfer boundary.

Uploads land in a PADOS-owned staging area, never in a project workspace. Each
file gets a SHA-256, a Source Identity, a classification and a project binding,
and becomes ``staged:<id>`` for use in a RemoteIntentEnvelope. Bulk transfer
uses external transport (for example SFTP into an inbox directory): the
transport moves bytes, PADOS assigns meaning by registering inbox files through
the same pipeline. PADOS embeds no FTP/SFTP server.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath

from pados.enterprise.classification import DataClassification, parse_classification
from pados.identity.fs_security import make_private_directory


class StagingState(StrEnum):
    STAGED = "STAGED"
    QUARANTINED = "QUARANTINED"


class ScanStatus(StrEnum):
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"
    MALWARE_SCAN_NOT_CONFIGURED = "MALWARE_SCAN_NOT_CONFIGURED"


class StagingError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class StagingQuotaExceeded(StagingError):
    """The actor, or the staging area, holds as much as it may until old uploads are removed."""


@dataclass(frozen=True)
class StagingQuota:
    """What may wait in the staging area (F-11). Room comes back when `pados storage cleanup` removes expired uploads."""

    actor_files: int = 500
    actor_bytes: int = 1024 * 1024 * 1024
    total_bytes: int = 4 * 1024 * 1024 * 1024


# A scanner returns True when content is clean. None means "not configured".
Scanner = Callable[[bytes], bool]

MAX_UPLOAD_BYTES = 64 * 1024 * 1024
_QUARANTINE_SUFFIXES = frozenset(
    {".exe", ".dll", ".bat", ".cmd", ".ps1", ".sh", ".msi", ".scr", ".com", ".vbs", ".jar"}
)
# Unfinished work of this module: an upload being written, an inbox file being copied. Never a finished record.
_PARTIAL = re.compile(r"\.(inbox|upload)-[0-9a-f]{20}")
_STAGED_ID = re.compile(r"stg-[0-9a-f]{20}")
_PARTIAL_LIFETIME_SECONDS = 24 * 3600
_WINDOWS_DEVICE = re.compile(r"(?i)^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.()+-]{0,199}")


def validate_upload_name(name: str) -> str:
    """Accept a plain file name only; reject traversal, absolute and device paths."""
    if not isinstance(name, str) or not name or "\x00" in name:
        raise StagingError("UPLOAD_NAME_INVALID")
    if "/" in name or "\\" in name or ".." in name:
        raise StagingError("UPLOAD_PATH_TRAVERSAL_REJECTED")
    if PurePosixPath(name).is_absolute() or PureWindowsPath(name).is_absolute() or ":" in name:
        raise StagingError("UPLOAD_ABSOLUTE_PATH_REJECTED")
    if _WINDOWS_DEVICE.match(name):
        raise StagingError("UPLOAD_DEVICE_PATH_REJECTED")
    if not _NAME.fullmatch(name):
        raise StagingError("UPLOAD_NAME_INVALID")
    return name


@dataclass(frozen=True)
class SourceIdentity:
    channel: str  # REMOTE_UPLOAD | BULK_EXTERNAL_TRANSFER
    actor_id: str
    original_name: str
    received_at: str


@dataclass(frozen=True)
class StagedFile:
    staged_id: str
    project_id: str
    sha256: str
    size_bytes: int
    classification: str
    state: StagingState
    scan_status: ScanStatus
    reasons: tuple[str, ...]
    source: SourceIdentity

    @property
    def ref(self) -> str:
        return f"staged:{self.staged_id}"

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["state"] = self.state.value
        data["scan_status"] = self.scan_status.value
        data["reasons"] = list(self.reasons)
        data["ref"] = self.ref
        return data


class StagingArea:
    def __init__(
        self,
        root: Path,
        *,
        scanner: Scanner | None = None,
        project_ceiling: Callable[[str], DataClassification | None],
        max_bytes: int = MAX_UPLOAD_BYTES,
        quota: StagingQuota | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        make_private_directory(self.root)
        self._scanner = scanner
        self._ceiling = project_ceiling
        self._max_bytes = max_bytes
        self._quota = quota or StagingQuota()
        self._writing = threading.Lock()
        self._remove_partials()

    @property
    def scanner_configured(self) -> bool:
        return self._scanner is not None

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def _remove_partials(self) -> None:
        """Folders a stopped process left half written or half removed. Without a record no upload can be read back."""
        oldest = time.time() - _PARTIAL_LIFETIME_SECONDS
        for entry in self.root.iterdir():
            unfinished = _PARTIAL.fullmatch(entry.name) or (
                _STAGED_ID.fullmatch(entry.name) and not (entry / "record.json").exists())
            if unfinished and not entry.is_symlink() and entry.lstat().st_mtime < oldest:
                shutil.rmtree(entry, ignore_errors=True)

    def _records(self) -> list[dict[str, object]]:
        names = [entry.name for entry in self.root.iterdir() if entry.name.startswith("stg-")]
        return [record for name in names if (record := self.get(name)) is not None]

    def uploads_of(self, actor_id: str, project_ids: Collection[str]) -> list[dict[str, object]]:
        """The records one actor uploaded to projects it may still see."""
        return [record for record in self._records() if record.get("project_id") in project_ids
                and isinstance(source := record.get("source"), dict) and source.get("actor_id") == actor_id]

    def _admit(self, actor_id: str, size: int, digest: str) -> Path | None:
        """Refuse an upload that does not fit; otherwise the stored copy of the same bytes, if there is one."""
        files = held = total = 0
        same: Path | None = None
        for record in self._records():
            record_size = record.get("size_bytes")
            bytes_held = record_size if isinstance(record_size, int) else 0
            total += bytes_held
            source = record.get("source")
            if isinstance(source, dict) and source.get("actor_id") == actor_id:
                files, held = files + 1, held + bytes_held
            if record.get("sha256") == digest:
                same = self._record_dir(str(record["staged_id"])) / "content.bin"
        if files + 1 > self._quota.actor_files or held + size > self._quota.actor_bytes:
            raise StagingQuotaExceeded("UPLOAD_QUOTA_EXCEEDED")
        if total + size > self._quota.total_bytes:
            raise StagingQuotaExceeded("STAGING_AREA_FULL")
        return same

    def _write(self, staged: StagedFile, content: bytes, same: Path | None) -> None:
        """All of a record or nothing: it is written beside its place and moved there when it is complete."""
        waiting = self.root / f".upload-{secrets.token_hex(10)}"
        make_private_directory(waiting)  # also below a folder that others can read
        try:
            # Stored under a fixed name: the client-chosen name is metadata only.
            if not _linked_copy(same, waiting / "content.bin", staged.sha256):
                (waiting / "content.bin").write_bytes(content)
            (waiting / "record.json").write_text(
                json.dumps(staged.to_dict(), sort_keys=True, indent=2), encoding="utf-8"
            )
            waiting.rename(self._record_dir(staged.staged_id))
        finally:
            shutil.rmtree(waiting, ignore_errors=True)

    def _record_dir(self, staged_id: str) -> Path:
        return self.root / staged_id

    def stage(
        self,
        *,
        project_id: str,
        actor_id: str,
        name: str,
        content: bytes,
        classification: str,
        channel: str = "REMOTE_UPLOAD",
    ) -> StagedFile:
        original = validate_upload_name(name)
        if len(content) > self._max_bytes:
            raise StagingError("UPLOAD_TOO_LARGE")
        level = parse_classification(classification)
        digest = hashlib.sha256(content).hexdigest()
        self._admit(actor_id, len(content), digest)  # before the scanner reads a file that would not be kept
        ceiling = self._ceiling(project_id)
        if ceiling is None:
            raise StagingError("PROJECT_NOT_REGISTERED")
        reasons: list[str] = []
        if not ceiling.permits(level):
            reasons.append("CLASSIFICATION_ABOVE_PROJECT_CEILING")
        if Path(original).suffix.lower() in _QUARANTINE_SUFFIXES:
            reasons.append("EXECUTABLE_CONTENT_TYPE")
        if self._scanner is None:
            scan = ScanStatus.MALWARE_SCAN_NOT_CONFIGURED
        else:
            scan = ScanStatus.CLEAN if self._scanner(content) else ScanStatus.INFECTED
            if scan is ScanStatus.INFECTED:
                reasons.append("MALWARE_SCAN_FAILED")
        staged = StagedFile(
            staged_id=f"stg-{secrets.token_hex(10)}",
            project_id=project_id,
            sha256=digest,
            size_bytes=len(content),
            classification=level.value,
            state=StagingState.QUARANTINED if reasons else StagingState.STAGED,
            scan_status=scan,
            reasons=tuple(reasons),
            source=SourceIdentity(
                channel=channel,
                actor_id=actor_id,
                original_name=original,
                received_at=datetime.now(UTC).isoformat(),
            ),
        )
        with self._writing:  # the listener is one process; two uploads cannot both take the last room
            self._write(staged, content, self._admit(actor_id, len(content), digest))
        return staged

    def get(self, staged_id: str) -> dict[str, object] | None:
        if not re.fullmatch(r"stg-[0-9a-f]{20}", staged_id):
            return None
        record = self._record_dir(staged_id) / "record.json"
        if not record.is_file():
            return None
        data: dict[str, object] = json.loads(record.read_text(encoding="utf-8"))
        return data

    def verify(self, staged_id: str) -> bool:
        record = self.get(staged_id)
        if record is None:
            return False
        content = (self._record_dir(staged_id) / "content.bin").read_bytes()
        return hashlib.sha256(content).hexdigest() == record["sha256"]


def _linked_copy(same: Path | None, target: Path, digest: str) -> bool:
    """One stored copy for the same bytes: a second name for a file that still has exactly this content.

    The file system counts the names, so removing one upload never takes the bytes of another. Where hard links are
    not possible the caller writes a copy.
    """
    if same is None:
        return False
    try:
        os.link(same, target, follow_symlinks=False)
        if hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            return True
        target.unlink()
    except (OSError, NotImplementedError):
        target.unlink(missing_ok=True)
    return False


class BulkInbox:
    """Registers files an external transport (e.g. SFTP) dropped into an inbox."""

    def __init__(self, inbox: Path, staging: StagingArea) -> None:
        self.inbox = Path(inbox).resolve(strict=True)
        self.staging = staging

    def register(
        self, *, project_id: str, actor_id: str, name: str, classification: str
    ) -> StagedFile:
        validate_upload_name(name)
        candidate = self.inbox / name
        try:
            info = os.lstat(candidate)
        except FileNotFoundError as exc:
            raise StagingError("INBOX_FILE_NOT_FOUND") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise StagingError("INBOX_FILE_NOT_REGULAR")
        if candidate.resolve().parent != self.inbox:
            raise StagingError("UPLOAD_PATH_TRAVERSAL_REJECTED")
        waiting = self.staging.root / f".inbox-{secrets.token_hex(10)}"
        make_private_directory(waiting)
        try:
            snapshot = _snapshot_checked_file(candidate, info, into=waiting, limit=self.staging.max_bytes)
            # Scan and staging use the PADOS-owned snapshot, never the transport-writable inbox file.
            return self.staging.stage(
                project_id=project_id,
                actor_id=actor_id,
                name=name,
                content=snapshot.read_bytes(),
                classification=classification,
                channel="BULK_EXTERNAL_TRANSFER",
            )
        finally:
            shutil.rmtree(waiting, ignore_errors=True)


_SNAPSHOT_CHUNK = 1024 * 1024


def _snapshot_checked_file(path: Path, checked: os.stat_result, *, into: Path, limit: int) -> Path:
    """Copy exactly the regular file that was checked into a PADOS-owned snapshot file.

    The inbox is writable by the external transport. The path is opened without following
    symlinks and without blocking (a FIFO swapped in cannot stall the open), the descriptor must
    be the checked regular inode, and a size/mtime change while copying refuses the file.
    """
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_BINARY", 0))
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise StagingError("INBOX_FILE_NOT_REGULAR") from exc
    snapshot = into / f".inbox-{secrets.token_hex(10)}.part"
    try:
        with os.fdopen(fd, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) != (checked.st_dev, checked.st_ino):
                raise StagingError("INBOX_FILE_CHANGED")
            copied = 0
            out_fd = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(out_fd, "wb") as target:
                while copied <= limit:
                    chunk = os.read(source.fileno(), min(_SNAPSHOT_CHUNK, limit + 1 - copied))
                    if not chunk:
                        break
                    target.write(chunk)
                    copied += len(chunk)
            after = os.fstat(source.fileno())
            if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise StagingError("INBOX_FILE_CHANGED")
    except BaseException:
        snapshot.unlink(missing_ok=True)
        raise
    return snapshot
