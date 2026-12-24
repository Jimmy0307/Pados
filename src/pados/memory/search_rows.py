# SPDX-License-Identifier: AGPL-3.0-only
"""The memory rows that match a question.

English uses the PostgreSQL full-text index and, when that finds nothing, single words. A question with characters
that index can not split (Chinese, Japanese, Korean) also runs the keyword ranking of the project knowledge search:
BM25 over words and character pairs. Vectors are not used here: the stored memory embedding is a hash, not a meaning.
Memories that a model found by meaning come from outside as ids (``related``) and are read by ``memory_rows_by_id``.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.models.context_memory import MemoryCandidate
from pados.project_knowledge.search import bm25
from pados.project_knowledge.terms import tokens
from pados.runtime_plane.tokens import estimate_tokens

CJK_REASON = "cjk_lexical"
MEANING_REASON = "meaning"
_MAX_TERMS = 512  # a question of the longest request text the product takes has fewer distinct pairs worth ranking
_MAX_ROWS = 2000
_WEAKEST = 0.1  # of the best match: one shared common pair is not a match
_FULL_SCORE = 100.0  # the best match weighs as much as the highest importance
_SELECT = """
SELECT mr.id, mr.project_id, mr.memory_type, mr.title, mr.content_summary, mr.source_type,
       mr.source_uri, mr.source_hash, mr.source_trust_level, mr.verification_status,
       mr.freshness_status, mr.importance, mr.retrieval_priority,
       authority.id AS authority_event_id,
       authority.authority_state,
       authority.version AS authority_version,
       authority.origin_type,
       authority.origin_actor_type,
       authority.origin_actor_id,
       authority.actor_type,
       authority.actor_id,
       authority.source_ref,
       authority.evidence_ref,
       authority.evidence_status,
       authority.result_ref,
       authority.run_id,
       authority.provider,
       authority.model,
       authority.runtime,
       authority.contract_id,
       authority.promotion_gate,
       CASE WHEN authority.authority_state IN ('PROMOTED', 'HUMAN_CONFIRMED')
            THEN TRUE ELSE FALSE END AS context_eligible,
       {keyword_rank} AS keyword_rank,
       {lexical_match_score} AS lexical_match_score,
        CASE mr.source_trust_level
         WHEN 'CANONICAL' THEN 60
         WHEN 'VERIFIED_GENERATED' THEN 45
         WHEN 'USER_CONFIRMED' THEN 40
         WHEN 'OBSERVED' THEN 30
         WHEN 'MODEL_INFERRED' THEN 10
         ELSE 0
       END AS trust_score,
        CASE mr.verification_status WHEN 'VERIFIED' THEN 100 ELSE 0 END AS verified_score,
        CASE mr.freshness_status WHEN 'CURRENT' THEN 50 WHEN 'UNKNOWN' THEN 10 ELSE -50 END
         AS freshness_score,
       :retrieval_reason AS retrieval_reason
 FROM memory_records mr
 LEFT JOIN LATERAL (
     SELECT mae.id, mae.authority_state, mae.version, mae.origin_type,
            mae.origin_actor_type, mae.origin_actor_id, mae.actor_type,
            mae.actor_id, mae.source_ref, mae.evidence_ref,
            mae.evidence_status, mae.result_ref, mae.run_id, mae.provider,
            mae.model, mae.runtime, mae.contract_id, mae.promotion_gate
     FROM memory_authority_events mae
     WHERE mae.memory_id = mr.id
     ORDER BY mae.version DESC
     LIMIT 1
 ) authority ON TRUE
 WHERE 1 = 1
  {project_filter}
  {type_filter}
  AND ({condition})
ORDER BY
   verified_score DESC,
   freshness_score DESC,
   trust_score DESC,
   lexical_match_score DESC,
   keyword_rank DESC,
   mr.importance DESC,
   mr.retrieval_priority DESC,
   mr.updated_at DESC
LIMIT :limit
"""


def _rows(session: Session, parameters: dict[str, Any], *, rank: str, score: str, condition: str,
          cross_project: bool) -> list[Mapping[str, Any]]:
    statement = _SELECT.format(
        keyword_rank=rank, lexical_match_score=score, condition=condition,
        project_filter="" if cross_project else "AND mr.project_id = CAST(:project_id AS uuid)",
        type_filter="AND mr.memory_type = ANY(:memory_types)" if parameters["memory_types"] else "")
    return [dict(row) for row in session.execute(text(statement), parameters).mappings()]


def _relaxed(session: Session, query: str, shared: dict[str, Any], cross_project: bool) -> list[Mapping[str, Any]]:
    """Any single word, for an English question whose words do not all occur in one memory."""
    words = _retrieval_tokens(query)
    if not words:
        return []
    names = [f"token_{index}" for index in range(len(words))]
    return _rows(
        session, {**shared, "retrieval_reason": "relaxed_fts",
                  **{name: f"%{word}%" for name, word in zip(names, words, strict=True)}},
        rank="0", cross_project=cross_project,
        score=" + ".join(f"CASE WHEN lower(mr.title) LIKE :{name} THEN 2 ELSE 0 END + "
                         f"CASE WHEN lower(mr.content_summary) LIKE :{name} THEN 1 ELSE 0 END" for name in names),
        condition=" OR ".join(f"lower(mr.title) LIKE :{name} OR lower(mr.content_summary) LIKE :{name}"
                              for name in names))


def _lexical(session: Session, terms: Sequence[str], shared: dict[str, Any], cross_project: bool,
             limit: int) -> list[dict[str, Any]]:
    escaped = [re.sub(r"([\\\\%_])", r"\\\1", term) for term in terms]
    found = _rows(session, {**shared, "limit": _MAX_ROWS, "retrieval_reason": CJK_REASON,
                            "terms": [f"%{term}%" for term in escaped]},
                  rank="0", score="0", cross_project=cross_project,
                  condition="normalize(mr.title || ' ' || mr.content_summary, NFKC) ILIKE ANY(:terms)")
    by_id = {UUID(str(row["id"])): row for row in found}
    hits = bm25(terms, [(key, f"{row['title']} {row['content_summary']}") for key, row in by_id.items()],
                total=len(by_id))
    best = hits[0].score if hits else 1.0
    return [{**by_id[hit.chunk], "lexical_match_score": _FULL_SCORE * hit.score / best}
            for hit in hits if hit.score >= best * _WEAKEST][:limit]


def search_memory_rows(
    session: Session,
    *,
    project_id: str,
    query: str,
    memory_types: tuple[str, ...],
    include_cross_project: bool = False,
    limit: int = 50,
) -> list[MemoryCandidate]:
    if not query.strip():
        raise ValueError("query must not be empty")
    shared: dict[str, Any] = {"project_id": project_id, "memory_types": list(memory_types), "limit": limit}
    rows = _rows(session, {**shared, "query": query, "retrieval_reason": "exact_fts"}, score="0",
                 rank="ts_rank(mr.search_vector, plainto_tsquery('english', :query))",
                 condition="mr.search_vector @@ plainto_tsquery('english', :query)",
                 cross_project=include_cross_project)
    terms = list(dict.fromkeys(tokens(query)))[:_MAX_TERMS]
    if any(not term.isascii() for term in terms):
        lexical = [_candidate(row) for row in _lexical(session, terms, shared, include_cross_project, limit)]
        known = {item.memory_id for item in lexical}
        return (lexical + [item for item in map(_candidate, rows) if item.memory_id not in known])[:limit]
    return [_candidate(row) for row in rows or _relaxed(session, query, shared, include_cross_project)]


def memory_rows_by_id(session: Session, *, project_id: str, ids: Sequence[str],
                      memory_types: tuple[str, ...]) -> list[MemoryCandidate]:
    """Memories of this project that another search named. An id of another project gives nothing."""
    if not ids:
        return []
    return [_candidate(row) for row in _rows(
        session, {"project_id": project_id, "memory_types": list(memory_types), "limit": len(ids), "ids": list(ids),
                  "retrieval_reason": MEANING_REASON},
        rank="0", score="0", condition="mr.id = ANY(CAST(:ids AS uuid[]))", cross_project=False)]


def _candidate(row: Mapping[str, Any]) -> MemoryCandidate:
    title, summary = str(row["title"]), str(row["content_summary"])
    return MemoryCandidate(
        memory_id=str(row["id"]),
        project_id=str(row["project_id"]),
        memory_type=str(row["memory_type"]),
        title=title,
        content_summary=summary,
        source_type=str(row["source_type"]),
        source_uri=str(row["source_uri"]),
        source_hash=str(row["source_hash"]) if row["source_hash"] is not None else None,
        source_trust_level=str(row["source_trust_level"]),
        verification_status=str(row["verification_status"]),
        freshness_status=str(row["freshness_status"]),
        importance=int(row["importance"]),
        retrieval_priority=int(row["retrieval_priority"]),
        estimated_tokens=estimate_tokens(f"{title}\n{summary}"),
        score=float(row["keyword_rank"] or 0) + float(row["lexical_match_score"] or 0)
        + float(row["importance"]) + float(row["retrieval_priority"]),
        retrieval_reason=str(row["retrieval_reason"]),
        authority_event_id=str(row["authority_event_id"])
        if row["authority_event_id"] is not None
        else None,
        authority_state=str(row["authority_state"] or "LEGACY_UNKNOWN"),
        authority_version=int(row["authority_version"])
        if row["authority_version"] is not None
        else None,
        context_eligible=bool(row["context_eligible"]),
        origin_type=str(row["origin_type"] or "UNKNOWN"),
        origin_actor_type=str(row["origin_actor_type"])
        if row["origin_actor_type"] is not None
        else None,
        origin_actor_id=str(row["origin_actor_id"])
        if row["origin_actor_id"] is not None
        else None,
        actor_type=str(row["actor_type"]) if row["actor_type"] is not None else None,
        actor_id=str(row["actor_id"]) if row["actor_id"] is not None else None,
        source_ref=str(row["source_ref"]) if row["source_ref"] is not None else None,
        evidence_ref=str(row["evidence_ref"])
        if row["evidence_ref"] is not None
        else None,
        evidence_status=str(row["evidence_status"] or "UNKNOWN"),
        result_ref=str(row["result_ref"]) if row["result_ref"] is not None else None,
        run_id=str(row["run_id"]) if row["run_id"] is not None else None,
        provider=str(row["provider"]) if row["provider"] is not None else None,
        model=str(row["model"]) if row["model"] is not None else None,
        runtime=str(row["runtime"]) if row["runtime"] is not None else None,
        contract_id=str(row["contract_id"]) if row["contract_id"] is not None else None,
        promotion_gate=str(row["promotion_gate"])
        if row["promotion_gate"] is not None
        else None,
    )


def _retrieval_tokens(query: str) -> list[str]:
    """ASCII words of two characters or more, for the fallback of an English question."""
    found = re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", query.casefold())
    return list(dict.fromkeys(word for word in found if len(word) >= 2))
