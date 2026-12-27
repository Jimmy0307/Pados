# SPDX-License-Identifier: AGPL-3.0-only
"""The private copy of an upload while it waits to be read, and the malware scan in front of it.

An upload is streamed to ``<root>/<job id>/source``: the job id is ours and the name is fixed, so nothing a person
typed ever becomes a path. The copy is deleted when the import succeeds, is cancelled, or fails for good; it stays only
while the same import can still be tried again. If PADOS ends before the job is recorded, ``upload_marks`` finds it. The person's own file is never opened for writing or moved.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from pados.config import Settings
from pados.identity.private_folders import make_private_folder
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import Format, check_content
from pados.remote.config import RemoteConfig
from pados.remote.scanner import build_scanner
from pados.remote.staging import Scanner, StagingError

_HEAD_BYTES = 2048


@dataclass(frozen=True)
class StagedFile:
    size: int
    content_hash: str


class Staging:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _folder(self, job: UUID) -> Path:
        return self.root / str(job)

    def _source(self, job: UUID) -> Path:
        return self._folder(job) / "source"

    async def receive(self, job: UUID, item: Format, stream: AsyncIterator[bytes]) -> StagedFile:
        """Write the stream, stopping at the format's ceiling. A refused or broken upload leaves nothing behind."""
        folder = self._folder(job)
        make_private_folder(self.root, parents=True, exist_ok=True)
        make_private_folder(folder)
        digest, size, head = hashlib.sha256(), 0, b""
        try:
            handle = os.open(self._source(job), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(handle, "wb") as target:
                async for block in stream:
                    size += len(block)
                    if size > item.max_bytes:
                        raise KnowledgeError("KNOWLEDGE_FILE_TOO_LARGE")
                    head = (head + block)[:_HEAD_BYTES] if len(head) < _HEAD_BYTES else head
                    digest.update(block)
                    target.write(block)
            if size == 0:
                raise KnowledgeError("KNOWLEDGE_FILE_EMPTY")
            check_content(item, head)
        except BaseException:
            self.discard(job)
            raise
        return StagedFile(size, digest.hexdigest())

    def read(self, job: UUID, content_hash: str) -> bytes:
        try:
            data = self._source(job).read_bytes()
        except OSError:
            raise KnowledgeError("KNOWLEDGE_STAGED_FILE_MISSING") from None
        if hashlib.sha256(data).hexdigest() != content_hash:
            raise KnowledgeError("KNOWLEDGE_STAGED_FILE_MISSING")
        return data

    def discard_abandoned(self, job: UUID) -> bool:
        """Remove the copy of an upload that ended without a job; False when the folder holds something else."""
        folder = self._folder(job)
        if folder.is_symlink() or folder.is_junction():
            return False
        if folder.exists() and any(item.name != "source" or item.is_symlink() or not item.is_file() for item in folder.iterdir()):
            return False
        self.discard(job)
        return True

    def discard(self, job: UUID) -> None:
        with contextlib.suppress(FileNotFoundError):
            shutil.rmtree(self._folder(job))


def scanner_state(settings: Settings) -> str:
    """``NOT_CONFIGURED``, ``CONFIGURED`` or ``INVALID`` (a named scanner that cannot be used blocks every import)."""
    try:
        return "CONFIGURED" if _scanner(settings) is not None else "NOT_CONFIGURED"
    except KnowledgeError:
        return "INVALID"


def _scanner(settings: Settings) -> Scanner | None:
    try:
        setting = settings.knowledge_malware_scanner or (
            RemoteConfig.load(settings.remote_config).malware_scanner if settings.remote_config else None)
        return build_scanner(setting or None)
    except (OSError, ValueError, KeyError, TypeError):
        raise KnowledgeError("KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE") from None


def scan(settings: Settings, data: bytes) -> str:
    """``CLEAN`` only when a scanner said so; without one the version is recorded as not scanned."""
    scanner = _scanner(settings)
    if scanner is None:
        return "NOT_CONFIGURED"
    try:
        clean = scanner(data)
    except StagingError:
        raise KnowledgeError("KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE") from None
    if not clean:
        raise KnowledgeError("KNOWLEDGE_MALWARE_FOUND")
    return "CLEAN"
