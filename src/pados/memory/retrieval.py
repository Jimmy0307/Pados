# SPDX-License-Identifier: AGPL-3.0-only
from dataclasses import dataclass

from sqlalchemy.orm import Session

from pados.memory import freshness, search_rows
from pados.memory.token_budget import BudgetRequest, BudgetResult, calculate_budget
from pados.models.context_memory import MemoryCandidate
from pados.project_knowledge.search import RRF_K

POLICY_VERSION = "p6.7-context-memory-v1"


@dataclass(frozen=True)
class RetrievalRequest:
    project_id: str
    query: str
    purpose: str
    max_tokens: int
    reserved_system_tokens: int = 200
    reserved_instruction_tokens: int = 200
    reserved_output_tokens: int = 400
    allowed_memory_types: tuple[str, ...] = ()
    include_cross_project: bool = False
    minimum_verification_status: str = "VERIFIED"
    related: tuple[str, ...] = ()  # ids another search found, best first; they are candidates like any other


def search_memory(session: Session, request: RetrievalRequest) -> list[MemoryCandidate]:
    candidates = freshness.refresh(session, search_rows.search_memory_rows(
        session,
        project_id=request.project_id,
        query=request.query,
        memory_types=request.allowed_memory_types,
        include_cross_project=request.include_cross_project,
    ))
    by_words = sorted(candidates, key=lambda item: (*_standing(item), -item.score, item.title))
    return _with_related(session, request, by_words) if request.related else by_words


def _standing(item: MemoryCandidate) -> tuple[bool, bool, bool]:
    return (item.verification_status != "VERIFIED", item.freshness_status != "CURRENT",
            item.source_trust_level != "CANONICAL")


def _with_related(session: Session, request: RetrievalRequest, by_words: list[MemoryCandidate]) -> list[MemoryCandidate]:
    """Both rankings by reciprocal rank fusion. The rows of ``related`` are read here, of this project only. The best of
    each ranking has the same place value: then the memory that holds the words comes first, not the one whose title does."""
    known = {item.memory_id for item in by_words}
    more = freshness.refresh(session, search_rows.memory_rows_by_id(
        session, project_id=request.project_id, memory_types=request.allowed_memory_types,
        ids=[identity for identity in request.related if identity not in known]))
    places: dict[str, float] = {}
    for ranking in ([item.memory_id for item in by_words], request.related):
        for position, identity in enumerate(ranking, start=1):
            places[identity] = places.get(identity, 0.0) + 1 / (RRF_K + position)
    return sorted([*by_words, *more], key=lambda item: (
        *_standing(item), -places[item.memory_id], item.memory_id not in known, item.title))


def retrieve_with_budget(session: Session, request: RetrievalRequest) -> BudgetResult:
    candidates = search_memory(session, request)
    return calculate_budget(
        BudgetRequest(
            max_tokens=request.max_tokens,
            reserved_system_tokens=request.reserved_system_tokens,
            reserved_instruction_tokens=request.reserved_instruction_tokens,
            reserved_output_tokens=request.reserved_output_tokens,
            project_id=request.project_id,
            purpose=request.purpose,
            allowed_memory_types=request.allowed_memory_types,
            minimum_verification_status=request.minimum_verification_status,
        ),
        candidates,
    )
