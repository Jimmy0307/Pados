# SPDX-License-Identifier: AGPL-3.0-only
"""Hybrid search over the passages one project may read.

Keyword ranking is BM25 over words and, for Chinese, Japanese and Korean, two-character pairs. Dense ranking is the
cosine similarity of the local embedding model, computed in PostgreSQL. The two rankings are merged by reciprocal
rank. Both queries start from the asking project's own documents and stop at the caller's classification ceiling, so
nothing outside them is ever ranked, counted or returned. The cross-encoder reranker is SHADOW: it never changes this
order.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.project_ids import project_view_id
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.documents import base_name
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.indexing import Embedder, vector_literal
from pados.project_knowledge.units import anchor_label

MAX_QUERY_CHARS, MAX_TERMS, MAX_CANDIDATES, DENSE_LIMIT, RRF_K = 500, 24, 2000, 50, 60
K1, B = 1.2, 0.75
_CJK = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff"
_TOKEN = re.compile(rf"[{_CJK}]+|[^\W_{_CJK}]+", re.UNICODE)
_READABLE = """
WITH readable AS (
    SELECT DISTINCT ON (m.project_document_id) m.id AS membership, m.project_document_id, m.document_version_id, m.ordinal, m.file_name,
           CASE WHEN m.embedded_model = :model THEN m.embedded_chunks ELSE 0 END AS embedded
    FROM corpus_project_document_versions m JOIN corpus_project_documents a ON a.id = m.project_document_id
    WHERE m.project_id = :p AND a.status = 'ACTIVE' AND a.classification = ANY(:levels)
    ORDER BY m.project_document_id, m.ordinal DESC)
"""


@dataclass(frozen=True)
class Hit:
    chunk: UUID
    text: str
    score: float


def tokens(value: str) -> list[str]:
    """Words, and overlapping character pairs for scripts written without spaces."""
    found: list[str] = []
    for match in _TOKEN.finditer(unicodedata.normalize("NFKC", value).casefold()):
        run = match.group()
        if re.match(rf"[{_CJK}]", run) and len(run) > 1:
            found.extend(run[i:i + 2] for i in range(len(run) - 1))
        else:
            found.append(run)
    return found


def bm25(terms: Sequence[str], candidates: Sequence[tuple[UUID, str]], *, total: int) -> list[Hit]:
    """``candidates`` holds every passage that contains a term (unless truncated), so document counts are exact."""
    counted = [(chunk, body, Counter(tokens(body))) for chunk, body in candidates]
    lengths = [sum(counts.values()) for _, _, counts in counted]
    average = (sum(lengths) / len(lengths)) if lengths else 1.0
    holding = {term: sum(1 for _, _, counts in counted if counts[term]) for term in terms}
    hits = []
    for (chunk, body, counts), length in zip(counted, lengths, strict=True):
        score = 0.0
        for term, documents in holding.items():
            if frequency := counts[term]:
                rarity = math.log(1 + (max(total, documents) - documents + 0.5) / (documents + 0.5))
                score += rarity * frequency * (K1 + 1) / (frequency + K1 * (1 - B + B * length / (average or 1.0)))
        if score > 0:
            hits.append(Hit(chunk, body, score))
    return sorted(hits, key=lambda hit: (-hit.score, str(hit.chunk)))


def _keyword(session: Session, scope: dict[str, Any], terms: Sequence[str]) -> tuple[list[Hit], bool]:
    escaped = [term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for term in terms]
    rows = session.execute(text(
        _READABLE + "SELECT c.id, c.normalized_text FROM corpus_chunks c JOIN readable USING (document_version_id) "
        "WHERE c.normalized_text ILIKE ANY(:q) ORDER BY c.id LIMIT :n"),
        {**scope, "q": [f"%{term}%" for term in escaped], "n": MAX_CANDIDATES + 1}).all()
    total = session.execute(text(_READABLE + "SELECT count(*) FROM corpus_chunks JOIN readable "
                                             "USING (document_version_id)"), scope).scalar_one()
    kept = [(row[0], row[1]) for row in rows[:MAX_CANDIDATES]]
    return bm25(terms, kept, total=int(total)), len(rows) > MAX_CANDIDATES


def _dense(session: Session, scope: dict[str, Any], embedder: Embedder, vector: Sequence[float]) -> list[Hit]:
    rows = session.execute(text(
        _READABLE + "SELECT c.id, c.normalized_text, 1 - (e.embedding <=> CAST(:v AS vector)) AS score "
        "FROM corpus_chunks c JOIN readable USING (document_version_id) "
        "JOIN corpus_chunk_embeddings e ON e.chunk_id = c.id AND e.model = :model WHERE c.chunk_order < readable.embedded "
        "ORDER BY score DESC, c.id LIMIT :n"),
        {**scope, "v": vector_literal(vector), "n": DENSE_LIMIT}).all()
    return [Hit(row[0], row[1], float(row[2])) for row in rows]


def fuse(keyword: Sequence[Hit], dense: Sequence[Hit]) -> list[tuple[UUID, float]]:
    """Reciprocal rank fusion: only positions count, because the two scores have different scales."""
    scores: dict[UUID, float] = {}
    for ranking in (keyword, dense):
        for position, hit in enumerate(ranking, start=1):
            scores[hit.chunk] = scores.get(hit.chunk, 0.0) + 1 / (RRF_K + position)
    return sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))


def _details(session: Session, scope: dict[str, Any], chunks: Sequence[UUID]) -> dict[UUID, Any]:
    rows = session.execute(text(
        _READABLE + "SELECT c.id AS chunk, e.id AS evidence, r.membership, e.char_start, e.char_end, x.normalized_text, x.anchor, "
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
           project_level: DataClassification, embedder: Embedder, limit: int = 10) -> dict[str, Any]:
    """The one release path for passages: whatever uses them later (a chat, for example) states its ceiling here.

    A document counts with the stricter of its own level and its project's level.
    """
    terms = list(dict.fromkeys(tokens(query[:MAX_QUERY_CHARS])))[:MAX_TERMS]
    if not terms:
        raise KnowledgeError("KNOWLEDGE_QUERY_EMPTY")
    levels = [level.value for level in DataClassification
              if max(level.rank, project_level.rank) <= ceiling.rank]
    scope: dict[str, Any] = {"p": project, "levels": levels, "model": embedder.model}
    withheld = session.execute(text(
        "SELECT count(*) FROM corpus_project_documents WHERE project_id = :p AND status = 'ACTIVE' "
        "AND NOT classification = ANY(:levels)"), scope).scalar_one()
    keyword, truncated = _keyword(session, scope, terms)
    session.rollback()  # reads only; no transaction stays open while the model computes
    reason = embedder.unavailable()
    vector = embedder.embed([query[:MAX_QUERY_CHARS]])[0] if reason is None else None
    dense = _dense(session, scope, embedder, vector) if vector is not None else []
    related = [hit for hit in dense if hit.score >= embedder.minimum_similarity]
    merged = fuse(keyword, related)[:limit]
    details = _details(session, scope, [chunk for chunk, _ in merged])
    by_word, by_meaning = {hit.chunk: hit for hit in keyword}, {hit.chunk: hit for hit in related}
    return {"query": query, "mode": "HYBRID" if dense else "KEYWORD", "semantic_unavailable": reason,
            "ceiling": ceiling.value, "withheld_documents": int(withheld), "candidates_truncated": truncated,
            "reranker": {"mode": "SHADOW", "applied": False},
            "results": [_result(details[chunk], score, by_word, by_meaning)
                        for chunk, score in merged if chunk in details]}
