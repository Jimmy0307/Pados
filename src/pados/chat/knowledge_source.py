# SPDX-License-Identifier: AGPL-3.0-only
"""Passages for a conversation from the project's knowledge base, together with its Markdown files.

The ceiling of every search is the classification the chosen model is authorized for. A document above it is never
read for the model; the reader is told how many were kept back. Each passage is read again just before use, so a
document that was removed or raised to a higher level in the meantime is not sent. A knowledge base that is not
available never stops a conversation: the answer says that it was not searched.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any, Protocol

from pados.chat.context import (
    KEY_LIKE_TEXT,
    SEARCH,
    ContextRequest,
    ContextSource,
    Omission,
    Passage,
    RetrievedContext,
)
from pados.chat.key_like import is_key_like
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError

MAX_HITS = 8
KNOWLEDGE = "knowledge base"
ABOVE_LEVEL, UNAVAILABLE = "KNOWLEDGE_ABOVE_LEVEL", "KNOWLEDGE_UNAVAILABLE"
_NOTHING_TO_SAY = frozenset({"KNOWLEDGE_NOT_CONFIGURED", "KNOWLEDGE_QUERY_EMPTY"})


class Knowledge(Protocol):
    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int) -> dict[str, Any]: ...

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]: ...


class KnowledgeSource:
    def __init__(self, knowledge: Knowledge) -> None:
        self._knowledge = knowledge

    def retrieve(self, request: ContextRequest) -> RetrievedContext:
        if request.mode != SEARCH or request.max_tokens <= 0:
            return RetrievedContext()
        try:
            found = self._knowledge.search(request.project_id, request.question, ceiling=request.classification,
                                           limit=MAX_HITS)
        except KnowledgeError as exc:
            return RetrievedContext() if exc.code in _NOTHING_TO_SAY else RetrievedContext(
                omissions=(Omission(KNOWLEDGE, UNAVAILABLE),))
        read = [self._read(request, item["evidence_id"]) for item in found["results"]]
        held = (Omission(f"{KNOWLEDGE} ({found['withheld_documents']})", ABOVE_LEVEL),) if found["withheld_documents"] else ()
        return RetrievedContext(tuple(item for item in read if isinstance(item, Passage)),
                                (*held, *(item for item in read if isinstance(item, Omission))))

    def _read(self, request: ContextRequest, evidence_id: str) -> Passage | Omission | None:
        try:
            item = self._knowledge.evidence(request.project_id, evidence_id)
        except KnowledgeError:  # removed since the search
            return None
        name = item["file_name"]
        if not request.classification.permits(DataClassification(item["classification"])):
            return Omission(KNOWLEDGE, ABOVE_LEVEL)
        if any(is_key_like(str(value or "")) for value in (item["text"], name, item["section"])):
            return Omission(KNOWLEDGE if is_key_like(name) else name, KEY_LIKE_TEXT)
        return Passage(name, item["content_hash"], 0, 0, item["quote"], place=item["anchor_label"],
                       document_id=item["document_id"], evidence_id=item["id"])


class ProjectSources:
    """The Markdown files and the knowledge base as one source. The knowledge base may use half of the room, and what
    the files leave."""

    def __init__(self, files: ContextSource, knowledge: ContextSource) -> None:
        self._files, self._knowledge = files, knowledge

    def retrieve(self, request: ContextRequest) -> RetrievedContext:
        known = self._knowledge.retrieve(request)
        first = _fitting(known.passages, request.max_tokens // 2)
        files = self._files.retrieve(replace(request, max_tokens=request.max_tokens - _size(first)))
        room = request.max_tokens - _size(files.passages)
        return RetrievedContext((*_fitting(known.passages, room), *files.passages), (*known.omissions, *files.omissions))


def _size(passages: Iterable[Passage]) -> int:
    return sum(item.tokens for item in passages)


def _fitting(passages: Iterable[Passage], room: int) -> tuple[Passage, ...]:
    """The best matches that fit, in order. The next match is not a truncation: a search always ends somewhere."""
    kept: list[Passage] = []
    for item in passages:
        if item.tokens <= room:
            kept.append(item)
            room -= item.tokens
    return tuple(kept)
