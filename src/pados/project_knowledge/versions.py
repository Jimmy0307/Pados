# SPDX-License-Identifier: AGPL-3.0-only
"""Old versions that nothing refers to: a preview, and their removal after it was confirmed.

The newest version of a document always stays, and so do the ``keep`` newest ones and everything younger than the chosen
age. A version also stays when a relationship, an answer, a work input, a result or anything else in PADOS names it
(``references``). The confirmation is the hash of the exact list. The list is computed again when every lock is held; if it
differs, nothing is deleted. What names versions lives in other databases and in files, which no lock here covers: a
reference that is committed to a place the last search has already read, until this transaction ends, is not seen. That
search can take minutes.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pados.corpus.associations import lock_content
from pados.corpus.project_ids import project_view_id
from pados.project_knowledge import originals
from pados.project_knowledge.documents import base_name, iso
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.references import pair
from pados.project_knowledge.removal import purge_unused, remember_levels

MAX_KEEP, MAX_AGE_DAYS = 100, 36_500
MAX_ONE_CLEANUP = 500  # versions; the next preview offers the rest
LOOK_AT = 2000  # old versions that one search looks for; it goes on until it finds one that nothing names
LOCK_SECONDS = 15  # for all locks of one removal together
Mentions = Callable[[Collection[str]], set[str]]
_OLD = """
SELECT m.id, m.project_document_id, a.document_id, m.document_version_id, m.ordinal, m.file_name, m.imported_at,
       v.file_size, left(v.content_hash, 64) AS digest, coalesce(a.title_override, a.title) AS title
FROM (SELECT x.*, row_number() OVER (PARTITION BY x.project_document_id ORDER BY x.ordinal DESC) AS place
      FROM corpus_project_document_versions x WHERE x.project_id = :p) m
JOIN corpus_project_documents a ON a.id = m.project_document_id
JOIN corpus_document_versions v ON v.id = m.document_version_id
WHERE m.place > :keep AND m.imported_at < now() - make_interval(days => :days)
ORDER BY m.imported_at, m.id LIMIT :n OFFSET :o
"""


@dataclass(frozen=True)
class OldVersions:
    keep: int = 1
    older_than_days: int = 0

    def __post_init__(self) -> None:
        if not 1 <= self.keep <= MAX_KEEP or not 0 <= self.older_than_days <= MAX_AGE_DAYS:
            raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")


@dataclass(frozen=True)
class _Version:
    membership: UUID
    document: UUID
    canonical: UUID
    stored: UUID
    ordinal: int
    file_name: str
    imported_at: datetime
    size: int
    digest: str
    title: str

    def view(self) -> dict[str, Any]:
        return {"document_id": str(self.document), "title": self.title, "version": self.ordinal,
                "file_name": base_name(self.file_name), "imported_at": iso(self.imported_at), "size_bytes": self.size}


@dataclass(frozen=True)
class _Sorted:
    free: list[_Version]
    named: list[_Version]
    more: bool


def _names(session: Session, versions: Sequence[_Version]) -> dict[UUID, set[str]]:
    spans: dict[UUID, list[UUID]] = {}
    for stored, span in session.execute(text("SELECT document_version_id, id FROM corpus_evidence_spans "
                                             "WHERE document_version_id = ANY(:v)"), {"v": [item.stored for item in versions]}):
        spans.setdefault(stored, []).append(UUID(str(span)))
    return {item.membership: {str(project_view_id(item.membership, span)) for span in spans.get(item.stored, ())}
            | {item.digest, pair(str(item.document), item.ordinal)} for item in versions}


def _related(session: Session, project: UUID) -> set[str]:
    """Evidence of relationships, whatever their state: a rejected proposal is still a record of a decision."""
    return {str(row) for row in session.execute(text(
        "SELECT DISTINCT item ->> 'evidence_id' FROM corpus_project_relationships CROSS JOIN LATERAL "
        "jsonb_array_elements(evidence) AS item WHERE project_id = :p"), {"p": project}).scalars() if row}


def _sorted_out(session: Session, project: UUID, rule: OldVersions, mentions: Mentions) -> _Sorted:
    """The oldest versions first. Versions that stay do not hide those behind them."""
    related, more = _related(session, project), True
    free: list[_Version] = []
    named: list[_Version] = []
    while more and not free:
        rows = session.execute(text(_OLD), {"p": project, "keep": rule.keep, "days": rule.older_than_days,
                                            "n": LOOK_AT + 1, "o": len(named)}).all()
        old, more = [_Version(*row) for row in rows[:LOOK_AT]], len(rows) > LOOK_AT
        names = _names(session, old)
        taken = related | mentions(set().union(*names.values()))
        free = [item for item in old if not names[item.membership] & taken]
        named += [item for item in old if names[item.membership] & taken]
    return _Sorted(free[:MAX_ONE_CLEANUP], named, more or len(free) > MAX_ONE_CLEANUP)


def _confirmation(project: UUID, free: list[_Version]) -> str:
    return hashlib.sha256(json.dumps([str(project), *(str(item.membership) for item in free)]).encode()).hexdigest()


def preview(session: Session, project: UUID, rule: OldVersions, mentions: Mentions) -> dict[str, Any]:
    found = _sorted_out(session, project, rule, mentions)
    return {"keep": rule.keep, "older_than_days": rule.older_than_days, "removes": [item.view() for item in found.free],
            "kept_named": [item.view() for item in found.named[:MAX_ONE_CLEANUP]], "kept_named_count": len(found.named),
            "more": found.more, "confirmation": _confirmation(project, found.free)}


def _busy(session: Session, project: UUID, documents: Collection[UUID]) -> bool:
    return session.execute(text(
        "SELECT 1 FROM corpus_knowledge_jobs WHERE project_id = :p AND status IN ('QUEUED', 'RUNNING') "
        "AND (target_document_id = ANY(:d) OR result_document_id = ANY(:d) OR (kind = 'REINDEX' AND target_document_id IS NULL)) "
        "LIMIT 1"), {"p": project, "d": list(documents)}).first() is not None


@contextmanager
def _bounded_wait() -> Iterator[None]:
    try:
        yield
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":  # lock_not_available: an import or another removal is at work
            raise KnowledgeError("KNOWLEDGE_DOCUMENT_BUSY") from None
        raise


def _wait_at_most(session: Session, seconds: float) -> None:
    if seconds <= 0:
        raise KnowledgeError("KNOWLEDGE_DOCUMENT_BUSY")
    session.execute(text("SELECT set_config('lock_timeout', :t, true)"), {"t": f"{max(1, int(seconds * 1000))}ms"})


def _lock(session: Session, free: Sequence[_Version]) -> None:
    """Contents in one order, then the versions: an import of the same bytes or a new relationship waits, or is seen."""
    until = time.monotonic() + LOCK_SECONDS
    for digest in sorted({item.digest for item in free}):
        _wait_at_most(session, until - time.monotonic())
        lock_content(session, digest)
    _wait_at_most(session, until - time.monotonic())
    session.execute(text("SELECT 1 FROM corpus_project_document_versions WHERE id = ANY(:m) ORDER BY id FOR UPDATE"),
                    {"m": [item.membership for item in free]})
    _wait_at_most(session, LOCK_SECONDS)


@_bounded_wait()
def remove(session: Session, project: UUID, rule: OldVersions, mentions: Mentions, *, confirmation: str,
           actor: str) -> dict[str, int]:
    """Delete exactly the confirmed versions. The document, its newest version and every named version stay."""
    free = _sorted_out(session, project, rule, mentions).free
    if confirmation == _confirmation(project, free):
        _lock(session, free)
        free = _sorted_out(session, project, rule, mentions).free  # what was written while this waited counts too
    if confirmation != _confirmation(project, free):
        raise KnowledgeError("KNOWLEDGE_PREVIEW_STALE")
    if _busy(session, project, {item.document for item in free}):
        raise KnowledgeError("KNOWLEDGE_DOCUMENT_BUSY")
    memberships = [item.membership for item in free]
    remember_levels(session, project, memberships)
    session.execute(text("DELETE FROM corpus_project_document_versions WHERE project_id = :p AND id = ANY(:m)"),
                    {"p": project, "m": memberships})
    purge_unused(session, [(item.stored, item.digest) for item in free], [item.canonical for item in free], actor)
    originals.release(session, [item.digest for item in free])
    return {"versions": len(free), "documents": len({item.document for item in free})}
