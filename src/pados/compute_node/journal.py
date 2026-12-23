# SPDX-License-Identifier: AGPL-3.0-only
"""What a node remembers of its jobs across a restart.

One small file per request: written before the job is acknowledged and again when it ends. It holds the job record
(ids, hashes, codes, the artifact reference) and a hash of the request, never the input text. After a restart a job
that had not ended is INTERRUPTED, which is final: the controller gets that answer instead of a silent second run.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.connectivity.storage import atomic_write_json, read_json

JOURNAL_SCHEMA = "pados.compute-node.job-journal.v1"
MAX_ENTRIES = 500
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
        self.root = state_dir / "jobs"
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
        files = sorted(self.root.glob("*.json"), key=lambda path: path.stat().st_mtime) if self.root.is_dir() else []
        entries: list[JournalEntry] = []
        for path in files:
            entry = _entry(read_json(path))
            if entry is None:
                continue  # unreadable: the job is unknown here, and the controller hears JOB_NOT_FOUND
            if not entry.terminal:
                entry = JournalEntry(entry.request_id, entry.request_sha256, {
                    **entry.record, "state": "INTERRUPTED", "error_code": "NODE_RESTARTED", "finished_at": now})
                self.write(entry)
            entries.append(entry)
        return self._pruned(entries)

    def _pruned(self, entries: list[JournalEntry]) -> list[JournalEntry]:
        for old in entries[:-self.max_entries]:
            self._path(old.request_id).unlink(missing_ok=True)
        return entries[-self.max_entries:]
