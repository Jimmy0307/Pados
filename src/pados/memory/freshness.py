# SPDX-License-Identifier: AGPL-3.0-only
"""Is a memory still what its source says? The hash kept with the memory is compared with the source as it is now.

Compared are files inside the memory's own project, registered artifacts, artifacts of runs, and accepted results.
Anything else (an observation, a web address, a path outside the project, a file that is too large) is NOT_CHECKED and
keeps its status. A changed or missing source marks the memory STALE with the existing ``mark_memory_stale``: it leaves
the context of workers and stays readable. Nothing is deleted, and nothing goes back to CURRENT by itself.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import replace
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.config import artifact_root, get_settings
from pados.memory import service
from pados.models.context_memory import FreshnessStatus, MemoryCandidate

MAX_SOURCE_BYTES = 32 * 1024 * 1024
RESULT_PREFIX = "result-candidate:"
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")


class SourceState(StrEnum):
    UNCHANGED = "UNCHANGED"
    CHANGED = "CHANGED"
    MISSING = "MISSING"
    NOT_CHECKED = "NOT_CHECKED"


_OUTDATED = frozenset({SourceState.CHANGED, SourceState.MISSING})


def _value(session: Session, sql: str, project_id: str, identity: str) -> Any:
    return session.execute(text(sql), {"p": project_id, "id": identity}).scalar_one_or_none()


def _uuid(value: str) -> str | None:
    try:
        return str(UUID(value))
    except ValueError:
        return None


def _file_state(path: Path, root: Path, expected: str) -> SourceState:
    """Links are followed before the boundary is checked, so a link can not lead out of ``root``."""
    try:
        resolved = path.resolve()
        if root.resolve() not in resolved.parents:
            return SourceState.NOT_CHECKED
        if not resolved.exists():
            return SourceState.MISSING if root.is_dir() else SourceState.NOT_CHECKED
        if not resolved.is_file() or resolved.stat().st_size > MAX_SOURCE_BYTES:
            return SourceState.NOT_CHECKED
        data = resolved.read_bytes()
    except (OSError, ValueError):
        return SourceState.NOT_CHECKED
    # A Markdown source is registered with the hash of its text, so other line endings are not a change.
    digests = {hashlib.sha256(data).hexdigest(), hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()}
    return SourceState.UNCHANGED if expected.lower() in digests else SourceState.CHANGED


def _local(value: str) -> Path | None:
    """A network share, in any spelling Windows accepts, is never contacted."""
    if "\x00" in value or value.replace("\\", "/").startswith("//"):
        return None
    return Path(value)


def _file_path(uri: str, root: Path) -> Path | None:
    if uri.lower().startswith("file:"):
        parts = urlsplit(uri)
        if parts.netloc not in {"", "localhost"}:
            return None
        name = unquote(parts.path)
        return _local(name[1:] if _DRIVE.match(name[1:]) else name)
    if not _DRIVE.match(uri) and _SCHEME.match(uri):
        return None
    local = _local(uri)
    return None if local is None else root / local  # an absolute path replaces the root; the boundary check decides


def check_source(session: Session, *, project_id: str, source_uri: str, source_hash: str | None) -> SourceState:
    if not source_hash:
        return SourceState.NOT_CHECKED
    kind, _, name = source_uri.partition(":")
    if source_uri.startswith(RESULT_PREFIX):
        digest = _value(session, "SELECT candidate_digest FROM result_acceptance_candidates WHERE candidate_id = :id "
                        "AND project_id = CAST(:p AS uuid)", project_id, name)
        if digest is None:
            return SourceState.MISSING
        return SourceState.UNCHANGED if str(digest).lower() == source_hash.lower() else SourceState.CHANGED
    if kind == "worker-artifact":
        path = _value(session, "SELECT path FROM worker_job_artifacts WHERE id = CAST(:id AS uuid) "
                      "AND project_id = CAST(:p AS uuid)", project_id, name) if _uuid(name) else None
        return _file_state(Path(str(path)), artifact_root(get_settings()), source_hash) if path else SourceState.NOT_CHECKED
    stored = _value(session, "SELECT canonical_root FROM context_project_registry WHERE project_id = CAST(:p AS uuid) "
                    "AND CAST(:id AS text) IS NOT NULL", project_id, name)
    if stored is None:
        return SourceState.NOT_CHECKED
    root = Path(str(stored))
    if kind == "artifact":
        path = _value(session, "SELECT canonical_path FROM memory_artifacts WHERE id = CAST(:id AS uuid) "
                      "AND project_id = CAST(:p AS uuid)", project_id, name) if _uuid(name) else None
        return _file_state(Path(str(path)), root, source_hash) if path else SourceState.NOT_CHECKED
    found = _file_path(source_uri, root)
    return SourceState.NOT_CHECKED if found is None else _file_state(found, root, source_hash)


def checked_status(session: Session, *, memory_id: str, project_id: str, source_uri: str, source_hash: str | None,
                   status: str) -> str:
    """The freshness of one memory after a look at its source; a CURRENT one whose source changed becomes STALE."""
    if status != FreshnessStatus.CURRENT.value or check_source(
            session, project_id=project_id, source_uri=source_uri, source_hash=source_hash) not in _OUTDATED:
        return status
    service.mark_memory_stale(session, memory_id=memory_id)
    return FreshnessStatus.STALE.value


def refresh(session: Session, candidates: Iterable[MemoryCandidate]) -> list[MemoryCandidate]:
    """The same memories, with STALE where the source is no longer what the memory was made from."""
    return [replace(item, freshness_status=checked_status(
        session, memory_id=item.memory_id, project_id=item.project_id, source_uri=item.source_uri,
        source_hash=item.source_hash, status=item.freshness_status)) for item in candidates]


def check_project(session: Session, project_id: str) -> dict[str, int]:
    """Compare every current memory of a project that names a source hash; how many were compared and marked."""
    rows = session.execute(text(
        "SELECT id::text AS id, source_uri, source_hash FROM memory_records WHERE project_id = CAST(:p AS uuid) "
        "AND freshness_status = 'CURRENT' AND source_hash IS NOT NULL ORDER BY id"), {"p": project_id}).mappings().all()
    states = [(str(row["id"]), check_source(session, project_id=project_id, source_uri=str(row["source_uri"]),
                                            source_hash=str(row["source_hash"]))) for row in rows]
    changed = [memory for memory, state in states if state in _OUTDATED]
    for memory in changed:
        service.mark_memory_stale(session, memory_id=memory)
    skipped = sum(1 for _, state in states if state is SourceState.NOT_CHECKED)
    return {"compared": len(states) - skipped, "not_checked": skipped, "marked_stale": len(changed)}
