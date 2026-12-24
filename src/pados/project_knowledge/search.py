# SPDX-License-Identifier: AGPL-3.0-only
"""Hybrid search over the passages one project may read.

Keyword ranking is BM25 over words and, for Chinese, Japanese and Korean, two-character pairs. Dense ranking is the
cosine similarity of the local embedding model, computed in PostgreSQL. The two rankings are merged by reciprocal
rank. Both queries start from the asking project's own documents and stop at the caller's classification ceiling, so
nothing outside them is ever ranked, counted or returned. The cross-encoder reranker is SHADOW: it never changes this
order.

A question of any length is searched with its telling words (see ``terms``), not with its first ones. Passages are ranked
in the database before the list is cut, so a large project does not lose its best passage to the order of its rows.
"""
from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.project_ids import project_view_id
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.documents import base_name
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.indexing import Embedder, query_vector, vector_literal
from pados.project_knowledge.terms import Choice, candidates, informative, parts, tokens
from pados.project_knowledge.units import anchor_label

MAX_CANDIDATES, DENSE_LIMIT, RRF_K = 2000, 50, 60
PART_CHARS, MAX_PARTS = 500, 4  # what the embedding model reads of a question
COUNTING_WORK = 1_500_000  # comparisons of a term with a passage while terms are chosen: about two seconds
K1, B = 1.2, 0.75
_READABLE = """
WITH readable AS (
    SELECT DISTINCT ON (m.project_document_id) m.id AS membership, m.project_document_id, m.document_version_id, m.ordinal, m.file_name,
           CASE WHEN m.embedded_model = :model THEN m.embedded_chunks ELSE 0 END AS embedded
    FROM corpus_project_document_versions m JOIN corpus_project_documents a ON a.id = m.project_document_id
    WHERE m.project_id = :p AND a.status = 'ACTIVE' AND a.classification = ANY(:levels)
      AND (CAST(:only AS uuid[]) IS NULL OR a.id = ANY(CAST(:only AS uuid[])))
    ORDER BY m.project_document_id, m.ordinal DESC)
"""


@dataclass(frozen=True)
class Hit:
    chunk: UUID
    text: str
    score: float


def _tie(body: str) -> bytes:
    """Ids are random, so equal scores follow the text: a new import of the same files ranks the same. A hash of it,
    because in the order of the characters an English passage would always come before a Chinese one."""
    return hashlib.sha256(body.encode()).digest()


def _order(hit: Hit) -> tuple[float, bytes, str]:
    """Best first."""
    return -hit.score, _tie(hit.text), str(hit.chunk)


@dataclass(frozen=True)
class _Counts:
    """How many of the ``counted`` passages contain each term."""

    total: int
    counted: int
    length: float  # the average, in characters
    holding: Mapping[str, int]

    def everywhere(self) -> dict[str, int]:
        """The same for all passages: exact when all were counted, else projected from the part that was."""
        return {term: math.ceil(found * self.total / max(self.counted, 1)) for term, found in self.holding.items()}


def _rarity(documents: int, total: int) -> float:
    return math.log(1 + (max(total, documents) - documents + 0.5) / (documents + 0.5))


def bm25(terms: Sequence[str], passages: Sequence[tuple[UUID, str]], *, total: int,
         holding: Mapping[str, int] | None = None) -> list[Hit]:
    """``passages`` holds every passage that contains a term, so document counts are exact. When that list was cut,
    ``holding`` gives the counts, or a common term would look rare."""
    counted = [(chunk, body, Counter(tokens(body))) for chunk, body in passages]
    lengths = [sum(counts.values()) for _, _, counts in counted]
    average = (sum(lengths) / len(lengths)) if lengths else 1.0
    known = holding or {}
    documents = {term: max(sum(1 for _, _, counts in counted if counts[term]), known.get(term, 0)) for term in terms}
    hits = []
    for (chunk, body, counts), length in zip(counted, lengths, strict=True):
        score = 0.0
        for term, held in documents.items():
            if frequency := counts[term]:
                score += _rarity(held, total) * frequency * (K1 + 1) / (
                    frequency + K1 * (1 - B + B * length / (average or 1.0)))
        if score > 0:
            hits.append(Hit(chunk, body, score))
    return sorted(hits, key=_order)


def _named(terms: Sequence[str]) -> dict[str, str]:
    return {f"t{number}": term for number, term in enumerate(terms)}


def _count(session: Session, scope: dict[str, Any], terms: Sequence[str]) -> _Counts:
    """Counted in all passages, or in as many as ``COUNTING_WORK`` allows. Ids are random, so their order is a sample."""
    total = int(session.execute(text(
        _READABLE + "SELECT count(*) FROM corpus_chunks JOIN readable USING (document_version_id)"), scope).scalar_one())
    most = max(COUNTING_WORK // len(terms), 1)
    named = _named(terms)
    row = session.execute(text(
        _READABLE + "SELECT count(*), coalesce(avg(length(low)), 1), "
        + ", ".join(f"count(*) FILTER (WHERE strpos(low, :{name}) > 0)" for name in named)
        + " FROM (SELECT lower(c.normalized_text) AS low FROM corpus_chunks c JOIN readable USING (document_version_id) "
        + ("ORDER BY c.id " if total > most else "") + "LIMIT :most) passages"),
        {**scope, **named, "most": most}).one()
    return _Counts(total, int(row[0]), float(row[1]), dict(zip(terms, (int(value) for value in row[2:]), strict=True)))


def _best(session: Session, scope: dict[str, Any], terms: Sequence[str], counts: _Counts) -> list[tuple[UUID, str]]:
    """The passages that contain a term, best first: BM25 on plain character matches, close enough for a first cut."""
    named, everywhere = _named(terms), counts.everywhere()
    norm = "(1 - CAST(:b AS float8) + CAST(:b AS float8) * length(low) / CAST(:average AS float8))"
    matches = {name: f"((length(low) - length(replace(low, :{name}, ''))) / length(:{name}))" for name in named}
    score = " + ".join(f"CASE WHEN strpos(low, :{name}) > 0 THEN CAST(:w{name} AS float8) * {found} / "
                       f"({found} + CAST(:k1 AS float8) * {norm}) ELSE 0 END" for name, found in matches.items())
    rows = session.execute(text(
        _READABLE + f"SELECT id, body FROM (SELECT id, body, {score} AS score FROM (SELECT c.id, c.normalized_text AS body, "
        "lower(c.normalized_text) AS low FROM corpus_chunks c JOIN readable USING (document_version_id) OFFSET 0) passages"
        ") ranked WHERE score > 0 ORDER BY score DESC, body COLLATE \"C\", id LIMIT :n"),
        {**scope, **named, "b": B, "k1": K1, "average": counts.length, "n": MAX_CANDIDATES + 1,
         **{f"w{name}": _rarity(everywhere.get(term, 0), counts.total) for name, term in named.items()}}).all()
    return [(row[0], row[1]) for row in rows]


def _keyword(session: Session, scope: dict[str, Any], asked: Choice) -> tuple[list[Hit], bool, bool]:
    """The ranking, whether its list was cut, and whether words of the question were left out."""
    counts = _count(session, scope, asked.terms)
    chosen = informative(asked, counts.holding, counted=counts.counted, total=counts.total)
    if not chosen.terms:
        return [], False, chosen.limited
    found = _best(session, scope, chosen.terms, counts)
    cut = len(found) > MAX_CANDIDATES
    ranked = bm25(chosen.terms, found[:MAX_CANDIDATES], total=counts.total,
                  holding=counts.everywhere() if cut else None)
    return ranked, cut, chosen.limited


def _dense(session: Session, scope: dict[str, Any], embedder: Embedder, vector: Sequence[float]) -> list[Hit]:
    rows = session.execute(text(
        _READABLE + "SELECT c.id, c.normalized_text, 1 - (e.embedding <=> CAST(:v AS vector)) AS score "
        "FROM corpus_chunks c JOIN readable USING (document_version_id) "
        "JOIN corpus_chunk_embeddings e ON e.chunk_id = c.id AND e.model = :model WHERE c.chunk_order < readable.embedded "
        "ORDER BY score DESC, c.normalized_text COLLATE \"C\", c.id LIMIT :n"),
        {**scope, "v": vector_literal(vector), "n": DENSE_LIMIT}).all()
    return [Hit(row[0], row[1], float(row[2])) for row in rows]


def _vectors(embedder: Embedder, pieces: Sequence[str]) -> tuple[list[tuple[float, ...]], str | None]:
    """A vector for each part of the question, or why there are none: the search then goes on with the keywords."""
    vectors: list[tuple[float, ...]] = []
    for piece in pieces:
        vector, reason = query_vector(embedder, piece)
        if vector is None:
            return [], reason
        vectors.append(vector)
    return vectors, None


def _nearest(session: Session, scope: dict[str, Any], embedder: Embedder,
             vectors: Sequence[Sequence[float]]) -> list[Hit]:
    """A passage is as near as it is to the nearest part of the question."""
    best: dict[UUID, Hit] = {}
    for vector in vectors:
        for hit in _dense(session, scope, embedder, vector):
            if hit.chunk not in best or best[hit.chunk].score < hit.score:
                best[hit.chunk] = hit
    return sorted(best.values(), key=_order)[:DENSE_LIMIT]


def fuse(keyword: Sequence[Hit], dense: Sequence[Hit]) -> list[tuple[UUID, float]]:
    """Reciprocal rank fusion: only positions count, because the two scores have different scales. Equal scores are
    common (the first of either ranking); then the text decides, which favours neither ranking."""
    scores: dict[UUID, float] = {}
    ties = {hit.chunk: _tie(hit.text) for hit in (*keyword, *dense)}
    for ranking in (keyword, dense):
        for position, hit in enumerate(ranking, start=1):
            scores[hit.chunk] = scores.get(hit.chunk, 0.0) + 1 / (RRF_K + position)
    return sorted(scores.items(), key=lambda item: (-item[1], ties[item[0]], str(item[0])))


def _details(session: Session, scope: dict[str, Any], chunks: Sequence[UUID]) -> dict[UUID, Any]:
    rows = session.execute(text(
        _READABLE + "SELECT c.id AS chunk, e.id AS evidence, r.membership, e.char_start, e.char_end, x.normalized_text, x.anchor - 'source_record' AS anchor, "
        "x.page_number, x.section, r.ordinal, r.file_name, a.id AS document, a.classification, "
        "coalesce(a.title_override, a.title) AS title FROM corpus_chunks c "
        "JOIN readable r USING (document_version_id) JOIN corpus_project_documents a ON a.id = r.project_document_id "
        "JOIN corpus_pages x ON x.id = c.page_id JOIN corpus_evidence_spans e ON e.chunk_id = c.id "
        "WHERE c.id = ANY(:c)"), {**scope, "c": list(chunks)}).mappings()
    return {row["chunk"]: row for row in rows}


def _result(row: Any, score: float, keyword: dict[UUID, Hit], dense: dict[UUID, Hit]) -> dict[str, Any]:
    anchor = dict(row["anchor"]) if row["anchor"] else {"kind": "page", "page": row["page_number"]}
    by_word, by_meaning = keyword.get(row["chunk"]), dense.get(row["chunk"])
    return {"evidence_id": str(project_view_id(row["membership"], row["evidence"])), "document_id": str(row["document"]), "title": row["title"],
            "classification": row["classification"], "version": row["ordinal"], "file_name": base_name(row["file_name"]),
            "unit": row["page_number"], "section": row["section"], "anchor": anchor, "anchor_label": anchor_label(anchor),
            "quote": row["normalized_text"][row["char_start"]:row["char_end"]][:600], "score": round(score, 6),
            "keyword_score": round(by_word.score, 4) if by_word else None,
            "similarity": round(by_meaning.score, 4) if by_meaning else None}


def search(session: Session, project: UUID, query: str, *, ceiling: DataClassification,
           project_level: DataClassification, embedder: Embedder, limit: int = 10,
           documents: Collection[UUID] | None = None) -> dict[str, Any]:
    """The one release path for passages: whatever uses them later (a chat, for example) states its ceiling here.

    A document counts with the stricter of its own level and its project's level. ``documents`` narrows the search to
    some of the project's documents; it never widens it.
    """
    asked = candidates(query)
    if not asked.terms:
        raise KnowledgeError("KNOWLEDGE_QUERY_EMPTY")
    levels = [level.value for level in DataClassification
              if max(level.rank, project_level.rank) <= ceiling.rank]
    scope: dict[str, Any] = {"p": project, "levels": levels, "model": embedder.model,
                             "only": None if documents is None else list(documents)}
    withheld = session.execute(text(
        "SELECT count(*) FROM corpus_project_documents WHERE project_id = :p AND status = 'ACTIVE' "
        "AND NOT classification = ANY(:levels) AND (CAST(:only AS uuid[]) IS NULL OR id = ANY(CAST(:only AS uuid[])))"),
        scope).scalar_one()
    keyword, truncated, limited = _keyword(session, scope, asked)
    session.rollback()  # reads only; no transaction stays open while the model computes
    pieces = parts(query, PART_CHARS, MAX_PARTS)
    vectors, reason = _vectors(embedder, pieces.terms)
    dense = _nearest(session, scope, embedder, vectors)
    related = [hit for hit in dense if hit.score >= embedder.minimum_similarity]
    merged = fuse(keyword, related)[:limit]
    details = _details(session, scope, [chunk for chunk, _ in merged])
    by_word, by_meaning = {hit.chunk: hit for hit in keyword}, {hit.chunk: hit for hit in related}
    return {"query": query, "mode": "HYBRID" if dense else "KEYWORD", "semantic_unavailable": reason,
            "ceiling": ceiling.value, "withheld_documents": int(withheld), "candidates_truncated": truncated,
            "question_limited": limited or (reason is None and pieces.limited),
            "reranker": {"mode": "SHADOW", "applied": False},
            "results": [_result(details[chunk], score, by_word, by_meaning)
                        for chunk, score in merged if chunk in details]}
