# SPDX-License-Identifier: AGPL-3.0-only
"""Finding memories by meaning on the Memory page, with the same local model and the same merge as the document search.

The vectors are a cache (``memory_text_embeddings``): one for each memory text and model, used only while the text is
still the one it was made from. A trigger removes them with the text: a vector says something about the text it was made
from, so none stays behind when a memory is redacted, and a foreign key removes them with the memory. States, promotion and what a worker is given do not know this table. Without the model the
page says why and the words alone are searched.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.project_knowledge.indexing import BATCH, NOT_THE_TEXTS, Embedder, query_vector, vector_literal, vectors_of
from pados.project_knowledge.search import DENSE_LIMIT, Hit, fuse
from pados.project_knowledge.tools import TEXT_REFUSED

NO_KNOWLEDGE = "EMBEDDING_DISABLED"
MAX_REFUSED_BATCHES = 64  # as many texts as the model's list of refused ones holds
MAX_FAILED_BATCHES = 4  # after so many the trouble is hardly the texts
_TEXT = "(m.title || E'\\n' || m.content_summary)"
_HASH = f"encode(sha256(convert_to({_TEXT}, 'UTF8')), 'hex')"
_CURRENT = ("memory_text_embeddings e ON e.memory_id = m.id AND e.model = :m AND e.text_hash = " + _HASH)


@dataclass(frozen=True)
class Meaning:
    """A question as the model reads it, or the reason why it could not."""

    model: str
    minimum: float
    vector: tuple[float, ...] | None
    reason: str | None


def ask(embedder: Embedder | None, query: str) -> Meaning | None:
    if embedder is None:
        return None
    vector, reason = query_vector(embedder, query)
    return Meaning(embedder.model, embedder.minimum_similarity, vector, reason)


def _related(session: Session, project_id: str, asked: Meaning) -> list[Hit]:
    rows = session.execute(text(
        f"SELECT m.id, {_TEXT}, 1 - (e.embedding <=> CAST(:v AS vector)) AS similarity FROM memory_records m JOIN {_CURRENT} "
        "WHERE m.project_id = CAST(:p AS uuid) ORDER BY 3 DESC, m.id LIMIT :n"),
        {"v": vector_literal(asked.vector or ()), "m": asked.model, "p": project_id, "n": DENSE_LIMIT})
    return [Hit(UUID(str(row[0])), row[1], float(row[2])) for row in rows if row[2] >= asked.minimum]


def usable_related(session: Session, project_id: str, embedder: Embedder, vectors: Sequence[Sequence[float]],
                   limit: int) -> list[str]:
    """The memories a worker may be given that are nearest to one of the vectors: confirmed, verified, current, and of
    this project alone. The memory search checks each of them again before it is used."""
    best: dict[str, float] = {}
    for vector in vectors:
        found = session.execute(text(
            "SELECT m.id::text, 1 - (e.embedding <=> CAST(:v AS vector)) AS similarity "
            f"FROM memory_records m JOIN {_CURRENT} JOIN LATERAL (SELECT authority_state FROM memory_authority_events a "
            "WHERE a.memory_id = m.id ORDER BY a.version DESC LIMIT 1) last "
            "ON last.authority_state IN ('PROMOTED', 'HUMAN_CONFIRMED') WHERE m.project_id = CAST(:p AS uuid) "
            "AND m.verification_status = 'VERIFIED' AND m.freshness_status = 'CURRENT' ORDER BY 2 DESC, m.id LIMIT :n"),
            {"v": vector_literal(vector), "m": embedder.model, "p": project_id, "n": limit})
        for identity, similarity in found:
            if similarity >= embedder.minimum_similarity:
                best[identity] = max(best.get(identity, 0.0), float(similarity))
    return sorted(best, key=lambda identity: (-best[identity], identity))[:limit]


def unread_projects(session: Session, model: str) -> list[str]:
    """Projects with a memory text that this model has not read. It is asked every few seconds, so no text is hashed: a
    trigger removes the vectors with every change of a text, and a missing vector says all."""
    return [str(row[0]) for row in session.execute(text(
        "SELECT DISTINCT m.project_id FROM memory_records m LEFT JOIN memory_text_embeddings e "
        "ON e.memory_id = m.id AND e.model = :m WHERE e.memory_id IS NULL AND m.project_id IS NOT NULL ORDER BY 1"),
        {"m": model})]


def joined(session: Session, project_id: str, words: Sequence[str], asked: Meaning) -> list[str]:
    """The ids of both rankings, best first. ``words`` is the order of the word search."""
    if asked.vector is None:
        return list(words)
    related = _related(session, project_id, asked)
    if not related:
        return list(words)
    ranked = [Hit(UUID(item), item, 1.0 / (place + 1)) for place, item in enumerate(words)]
    return [str(identity) for identity, _ in fuse(ranked, related)]


def _counts(session: Session, project_id: str, model: str) -> tuple[int, int]:
    row = session.execute(text(f"SELECT count(e.memory_id), count(*) FROM memory_records m LEFT JOIN {_CURRENT} "
                               "WHERE m.project_id = CAST(:p AS uuid)"), {"m": model, "p": project_id}).one()
    return int(row[0]), int(row[1])


def state(session: Session, project_id: str, embedder: Embedder | None, asked: Meaning | None = None) -> dict[str, Any]:
    """How memories are searched now: with the model or by words only, why, and how many the model has read."""
    if embedder is None:
        return {"mode": "KEYWORD", "reason": NO_KNOWLEDGE, "indexed": 0, "total": 0}
    indexed, total = _counts(session, project_id, embedder.model)
    reason = asked.reason if asked else embedder.unavailable()
    return {"mode": "HYBRID" if reason is None and indexed else "KEYWORD", "reason": reason, "indexed": indexed,
            "total": total}


def read_some(session_of: Callable[[], AbstractContextManager[Session]], project_id: str,
              embedder: Embedder) -> tuple[int, str | None]:
    """Let the model read the next few texts it has not read: how many it read, and what went wrong.

    A text that the model refuses stays unread, and the newest come first: a batch of which none could be read is passed
    over, so that such texts do not keep the older ones from being read."""
    first: str | None = None
    failed = 0
    for batch in range(MAX_REFUSED_BATCHES + 1):
        if reason := embedder.unavailable():
            return 0, reason
        with session_of() as session:
            rows = _unread(session, project_id, embedder.model, batch * BATCH)
        found, reason = vectors_of(embedder, [row[1] for row in rows])  # no transaction is open while the model computes
        first = first or reason
        if found:
            with session_of() as session:
                _store(session, embedder.model, [(rows[place][0], rows[place][2]) for place in found], list(found.values()))
            return len(found), first
        failed += reason != TEXT_REFUSED
        if len(rows) < BATCH or reason in NOT_THE_TEXTS or failed == MAX_FAILED_BATCHES:
            break
    return 0, first


def _unread(session: Session, project_id: str, model: str, passed: int) -> Sequence[Any]:
    return session.execute(text(
        f"SELECT m.id, {_TEXT}, {_HASH} FROM memory_records m LEFT JOIN {_CURRENT} WHERE e.memory_id IS NULL "
        "AND m.project_id = CAST(:p AS uuid) ORDER BY m.created_at DESC, m.id LIMIT :n OFFSET :o"),
        {"m": model, "p": project_id, "n": BATCH, "o": passed}).all()


def index_some(session_of: Callable[[], AbstractContextManager[Session]], project_id: str,
               embedder: Embedder | None) -> dict[str, Any]:
    """Let the model read the next few texts it has not read. The page asks again until all are done."""
    if embedder is None:
        return {"mode": "KEYWORD", "reason": NO_KNOWLEDGE, "indexed": 0, "total": 0}
    _, reason = read_some(session_of, project_id, embedder)
    with session_of() as session:
        return {**state(session, project_id, embedder), "reason": reason}


def _store(session: Session, model: str, texts: Sequence[tuple[Any, str]], vectors: Sequence[Sequence[float]]) -> None:
    session.execute(text(  # a memory deleted or changed meanwhile is skipped; the row lock lets a change wait for this
        "INSERT INTO memory_text_embeddings(memory_id, model, text_hash, embedding) "
        f"SELECT m.id, :m, CAST(:h AS text), CAST(:v AS vector) FROM memory_records m WHERE m.id = :i AND {_HASH} = CAST(:h AS text) FOR UPDATE "
        "ON CONFLICT (memory_id, model) DO UPDATE SET text_hash = excluded.text_hash, embedding = excluded.embedding, "
        "created_at = now()"),
        [{"i": identity, "m": model, "h": digest, "v": vector_literal(vector)}
         for (identity, digest), vector in zip(texts, vectors, strict=True)])
