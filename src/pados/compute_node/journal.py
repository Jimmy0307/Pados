# SPDX-License-Identifier: AGPL-3.0-only
"""What a node remembers of its jobs across a restart.

One small file per request: written before the job is acknowledged and again when it ends. It holds the job record
(ids, hashes, codes, the artifact reference) and a hash of the request, never the input text. After a restart a job
that had not ended is INTERRUPTED, which is final: the controller gets that answer instead of a silent second run.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.compute_node.artifacts import private_directory
from pados.connectivity.storage import atomic_write_json, read_json

JOURNAL_SCHEMA = "pados.compute-node.job-journal.v1"
MAX_ENTRIES = 500
MAX_AGE_SECONDS = 7 * 86_400.0  # far longer than any computer waits for a device
CANCELLED_SCHEMA = "pados.compute-node.cancelled-early.v1"
CANCELLED_NAME = "cancelled-early.list"  # not ``*.json``: an earlier version of the node takes it for no job and leaves it
MAX_CANCELLED = 5000
CANCELLED_SECONDS = 86_400.0  # longer than the longest work and the longest wait for a device together (an hour each)
_TERMINAL = frozenset({"SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT", "INTERRUPTED"})


@dataclass(frozen=True)
class JournalEntry:
    request_id: str
    request_sha256: str
    record: dict[str, Any]

    @property
    def job_id(self) -> str:
        return str(self.record["job_id"])

    @property
    def terminal(self) -> bool:
        return self.record.get("state") in _TERMINAL


def request_sha256(request: dict[str, Any]) -> str:
    encoded = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _entry(document: Any) -> JournalEntry | None:
    if not isinstance(document, dict) or document.get("schema") != JOURNAL_SCHEMA:
        return None
    record, request_id, digest = document.get("record"), document.get("request_id"), document.get("request_sha256")
    if not isinstance(record, dict) or not isinstance(record.get("job_id"), str) \
            or not isinstance(request_id, str) or not isinstance(digest, str):
        return None
    return JournalEntry(request_id, digest, record)


class JobJournal:
    def __init__(self, state_dir: Path, *, max_entries: int = MAX_ENTRIES) -> None:
        self.root = private_directory(state_dir.resolve() / "jobs")
        self.max_entries = max_entries

    def _path(self, request_id: str) -> Path:
        return self.root / f"{hashlib.sha256(request_id.encode('utf-8')).hexdigest()}.json"

    def write(self, entry: JournalEntry) -> None:
        """Durable when this returns; an ``OSError`` reaches the caller, which then must not acknowledge the job."""
        atomic_write_json(self._path(entry.request_id), {
            "schema": JOURNAL_SCHEMA, "request_id": entry.request_id, "request_sha256": entry.request_sha256,
            "record": entry.record})

    def load(self, *, now: str) -> list[JournalEntry]:
        """Every readable entry, oldest first; a job that was open when the node stopped is closed as INTERRUPTED."""
        self.prune()
        entries: list[JournalEntry] = []
        for path in self._files():
            entry = _entry(read_json(path))
            if entry is None:
                continue  # unreadable: the job is unknown here, and the controller hears JOB_NOT_FOUND
            if not entry.terminal:
                entry = JournalEntry(entry.request_id, entry.request_sha256, {
                    **entry.record, "state": "INTERRUPTED", "error_code": "NODE_RESTARTED", "finished_at": now})
                self.write(entry)
            entries.append(entry)
        return entries

    def cancelled(self) -> dict[str, float]:
        """The requests that were cancelled before they were admitted, and when, oldest first."""
        document = read_json(self.root / CANCELLED_NAME)
        found = document.get("cancelled") if isinstance(document, dict) and document.get("schema") == CANCELLED_SCHEMA else None
        if not isinstance(found, dict):
            return {}
        return {name: float(at) for name, at in sorted(found.items(), key=lambda item: item[1]) if type(at) in (int, float)}

    def write_cancelled(self, cancelled: dict[str, float]) -> None:
        """Durable when this returns, like ``write``."""
        atomic_write_json(self.root / CANCELLED_NAME, {"schema": CANCELLED_SCHEMA, "cancelled": cancelled})

    def _files(self) -> list[Path]:
        return sorted(self.root.glob("*.json"), key=lambda path: path.stat().st_mtime)

    def prune(self) -> None:
        """Keep the newest entries, and none that is too old. Called while the node runs, so it never grows on."""
        files, limit = self._files(), time.time() - MAX_AGE_SECONDS
        surplus = set(files[:max(0, len(files) - self.max_entries)])
        for path in files:
            if path in surplus or path.stat().st_mtime < limit:
                path.unlink(missing_ok=True)
