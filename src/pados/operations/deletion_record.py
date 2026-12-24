# SPDX-License-Identifier: AGPL-3.0-only
"""What a person deleted with ``pados storage delete-records``: an append-only file, each line bound to the one before.

One line is written and flushed before anything is deleted, one with the result afterwards. If the first can not be
written, nothing is deleted. No command deletes or shortens this file. It holds kinds, numbers and times, no content.
"""
from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pados.execution.context import canonical_hash
from pados.lifecycle.fswalk import FsPolicyError, fsync_directory
from pados.lifecycle.locking import ensure_durable_dir, exclusive_lock

SCHEMA, FILE = "pados.record-deletions.v1", "record-deletions.jsonl"
STARTED, COMPLETED, FAILED = "STARTED", "COMPLETED", "FAILED"
_GENESIS = "0" * 64


class DeletionRecordError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class DeletionRecord:
    def __init__(self, path: Path) -> None:
        self.path = path

    def entries(self) -> list[dict[str, Any]]:
        """Every line, after the chain was checked."""
        try:
            if not stat.S_ISREG(os.lstat(self.path).st_mode):
                raise ValueError("not a file")
            found = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
            before = _GENESIS
            for entry in found:
                body = {key: value for key, value in entry.items() if key != "hash"}
                if entry["before"] != before or canonical_hash(body) != entry["hash"]:
                    raise ValueError("chain")
                before = entry["hash"]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise DeletionRecordError("RECORDS_AUDIT_DAMAGED") from None
        return found

    def _append(self, deletion_id: str, state: str, kind: str, facts: dict[str, Any]) -> None:
        try:
            ensure_durable_dir(self.path.parent)
            with exclusive_lock(self.path.with_name(f"{self.path.name}.lock")):
                known = self.entries()
                entry = {"schema": SCHEMA, "deletion_id": deletion_id, "state": state, "kind": kind, **facts,
                         "at": datetime.now(UTC).isoformat(), "before": known[-1]["hash"] if known else _GENESIS}
                line = json.dumps({**entry, "hash": canonical_hash(entry)}, sort_keys=True) + "\n"
                descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    os.write(descriptor, line.encode("utf-8"))
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                fsync_directory(self.path.parent)
        except (OSError, FsPolicyError):
            raise DeletionRecordError("RECORDS_AUDIT_NOT_WRITTEN") from None

    def started(self, kind: str, expired: int) -> str:
        deletion_id = str(uuid4())
        self._append(deletion_id, STARTED, kind, {"expired": expired})
        return deletion_id

    def completed(self, deletion_id: str, kind: str, removed: int) -> None:
        self._append(deletion_id, COMPLETED, kind, {"removed": removed})

    def failed(self, deletion_id: str, kind: str, code: str) -> None:
        self._append(deletion_id, FAILED, kind, {"code": code})
