# SPDX-License-Identifier: AGPL-3.0-only
"""Passages for a conversation from the project's knowledge base, together with its Markdown files.

The ceiling of every search is the classification the chosen model is authorized for. A document above it is never
read for the model; the reader is told how many were kept back. Each passage is read again just before use, so a
document that was removed or raised to a higher level in the meantime is not sent. A knowledge base that is not
available never stops a conversation: the answer says that it was not searched.

A follow-up question is searched twice: alone, and together with the person's question before it. Both rankings take
turns, so "and the second one?" finds its subject and a change of subject is not drowned by the old one. No model
rewrites a question. Documents a person chose are given whole when they fit, otherwise by their best passages.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from itertools import zip_longest
from typing import Any, Protocol

from pados.chat.context import (
    KEY_LIKE_TEXT,
    OVER_BUDGET,
    SEARCH,
    SELECTED,
    SOURCE_OVERHEAD,
    UNREADABLE,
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
# Of each chosen document, so many passages are looked at; reading ends after so many that could not be given.
MAX_CHOSEN, MAX_MISSES = 2_000, 8
KNOWLEDGE = "knowledge base"
ABOVE_LEVEL, UNAVAILABLE = "KNOWLEDGE_ABOVE_LEVEL", "KNOWLEDGE_UNAVAILABLE"
QUESTION_SHORTENED = "QUESTION_SHORTENED"  # words of a very long question were not searched
FILE_ABOVE_LEVEL = "FILE_LEVEL_NOT_PERMITTED"  # above the level, or the level could not be read
_NOTHING_TO_SAY = frozenset({"KNOWLEDGE_NOT_CONFIGURED", "KNOWLEDGE_QUERY_EMPTY"})


class Knowledge(Protocol):
    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int,
               document_ids: Collection[str] | None = None) -> dict[str, Any]: ...

    def reading_order(self, project_id: str, document_ids: Collection[str], *, limit: int) -> list[dict[str, Any]]: ...

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]: ...

    def levels(self, project_id: str, *, document_ids: Collection[str],
               hashes: Collection[str]) -> dict[str, DataClassification]: ...


class KnowledgeSource:
    def __init__(self, knowledge: Knowledge) -> None:
        self._knowledge = knowledge

    def retrieve(self, request: ContextRequest) -> RetrievedContext:
        chosen = request.mode == SELECTED and bool(request.knowledge_documents)
        if (request.mode != SEARCH and not chosen) or request.max_tokens <= 0:
            return RetrievedContext()
        try:
            return self._chosen(request) if chosen else self._searched(request)
        except KnowledgeError as exc:
            return RetrievedContext() if exc.code in _NOTHING_TO_SAY and not chosen else RetrievedContext(
                omissions=(Omission(KNOWLEDGE, UNAVAILABLE),))

    def _search(self, request: ContextRequest, **options: Any) -> tuple[list[str], list[Omission]]:
        """The best evidence ids, and what the search says about itself."""
        asked = [request.question]
        if request.earlier:
            asked = [f"{request.earlier}\n{request.question}", request.question]
        rankings: list[list[str]] = []
        notes: dict[Omission, None] = {}
        for text in asked:
            try:
                found = self._knowledge.search(request.project_id, text, ceiling=request.classification, limit=MAX_HITS,
                                               **options)
            except KnowledgeError as exc:
                if exc.code != "KNOWLEDGE_QUERY_EMPTY":
                    raise
                continue
            rankings.append([item["evidence_id"] for item in found["results"]])
            if found["withheld_documents"]:
                notes[Omission(f"{KNOWLEDGE} ({found['withheld_documents']})", ABOVE_LEVEL)] = None
            if found.get("question_limited"):
                notes[Omission(KNOWLEDGE, QUESTION_SHORTENED)] = None
        turns = (item for row in zip_longest(*rankings) for item in row if item is not None)
        return list(dict.fromkeys(turns))[:MAX_HITS], list(notes)

    def _searched(self, request: ContextRequest) -> RetrievedContext:
        best, notes = self._search(request)
        read = [self._read(request, item) for item in best]
        return RetrievedContext(tuple(item for item in read if isinstance(item, Passage)),
                                (*notes, *(item for item in read if isinstance(item, Omission))))

    def _chosen(self, request: ContextRequest) -> RetrievedContext:
        """The best passages first while there is room, then handed over in the order of the text."""
        order = self._knowledge.reading_order(request.project_id, request.knowledge_documents, limit=MAX_CHOSEN)
        names = {item["document_id"]: KNOWLEDGE if is_key_like(item["file_name"]) else item["file_name"] for item in order
                 if request.classification.permits(DataClassification(item["classification"]))}
        owner = {item["evidence_id"]: item["document_id"] for item in order if item["document_id"] in names}
        best, notes = self._search(request, document_ids=request.knowledge_documents)
        kept, unread, left_out = self._fill(request, [*(item for item in best if item in owner), *owner])
        lengths = Counter(owner.values())
        cut = {owner[item] for item in left_out} | {item for item in names if lengths[item] >= MAX_CHOSEN}
        known = {item["document_id"] for item in order}
        if set(request.knowledge_documents) - known:
            unread.append(Omission(KNOWLEDGE, UNREADABLE))
        if known - set(names):
            unread.append(Omission(KNOWLEDGE, ABOVE_LEVEL))
        counted = {item.reason for item in notes}  # the search already named the withheld documents, with their number
        unread = [item for item in unread if item.reason != ABOVE_LEVEL or ABOVE_LEVEL not in counted]
        over = [Omission(names[item], OVER_BUDGET) for item in names if item in cut]
        return RetrievedContext(tuple(kept[item] for item in owner if item in kept),
                                tuple(dict.fromkeys([*notes, *unread, *over])))

    def _fill(self, request: ContextRequest, wanted: list[str]) -> tuple[dict[str, Passage], list[Omission], list[str]]:
        """What fits of ``wanted``, in that order: the passages, what could not be read, and the ids left out."""
        room, misses = request.max_tokens, 0
        kept: dict[str, Passage] = {}
        unread: list[Omission] = []
        left_out: list[str] = []
        for evidence_id in dict.fromkeys(wanted):
            item = self._read(request, evidence_id) if misses < MAX_MISSES else None
            if isinstance(item, Passage) and item.tokens + SOURCE_OVERHEAD <= room:
                room -= item.tokens + SOURCE_OVERHEAD
                kept[evidence_id] = item
                continue
            misses += 1
            if isinstance(item, Omission):
                unread.append(item)
            else:
                left_out.append(evidence_id)
        return kept, unread, left_out

    def still_allowed(self, project_id: str, sources: Sequence[Mapping[str, Any]],
                      classification: DataClassification) -> list[bool]:
        """A document that was removed or raised above the level is refused. So is a file whose content was imported
        with a higher level. When the knowledge base cannot answer, nothing it could restrict is sent."""
        if not sources:
            return []
        try:
            known = self._knowledge.levels(project_id, document_ids={item["document_id"] for item in sources if item.get("document_id")},
                                           hashes={item["sha256"] for item in sources})
        except KnowledgeError as exc:
            free = exc.code == "KNOWLEDGE_NOT_CONFIGURED"
            return [free and item.get("document_id") is None for item in sources]
        return [_permitted(item, known, classification) for item in sources]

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


def _permitted(item: Mapping[str, Any], known: Mapping[str, DataClassification], ceiling: DataClassification) -> bool:
    document = item.get("document_id")
    if document is not None:
        return document in known and ceiling.permits(known[document])
    level = known.get(item["sha256"])
    return level is None or ceiling.permits(level)


class ProjectSources:
    """The Markdown files and the knowledge base as one source. The knowledge base may use half of the room, and what
    the files leave."""

    def __init__(self, files: ContextSource, knowledge: ContextSource) -> None:
        self._files, self._knowledge = files, knowledge

    def retrieve(self, request: ContextRequest) -> RetrievedContext:
        if request.mode == SELECTED:
            return self._chosen(request)
        known = self._knowledge.retrieve(request)
        first = _fitting(known.passages, request.max_tokens // 2)
        files = self._checked(request, self._files.retrieve(replace(request, max_tokens=request.max_tokens - _size(first))))
        room = request.max_tokens - _size(files.passages)
        return RetrievedContext((*_fitting(known.passages, room), *files.passages), (*known.omissions, *files.omissions))

    def _chosen(self, request: ContextRequest) -> RetrievedContext:
        """Each kind may use what the other leaves; when both need more, each gets half."""
        known = self._knowledge.retrieve(request)
        half = request.max_tokens // 2
        if not request.documents or _size(known.passages) <= half:
            files = self._files.retrieve(replace(request, max_tokens=request.max_tokens - _size(known.passages)))
        else:
            files = self._files.retrieve(replace(request, max_tokens=half))
            known = self._knowledge.retrieve(replace(request, max_tokens=request.max_tokens - _size(files.passages)))
        files = self._checked(request, files)
        return RetrievedContext((*known.passages, *files.passages), (*known.omissions, *files.omissions))

    def still_allowed(self, project_id: str, sources: Sequence[Mapping[str, Any]],
                      classification: DataClassification) -> list[bool]:
        return self._knowledge.still_allowed(project_id, sources, classification)

    def _checked(self, request: ContextRequest, found: RetrievedContext) -> RetrievedContext:
        """A file of the project folder that is also in the knowledge base has the level it was given there."""
        documents = {item.document: {"sha256": item.sha256} for item in found.passages}
        allowed = dict(zip(documents, self.still_allowed(request.project_id, list(documents.values()),
                                                         request.classification), strict=True))
        held = tuple(Omission(name, FILE_ABOVE_LEVEL) for name, ok in allowed.items() if not ok)
        return RetrievedContext(tuple(item for item in found.passages if allowed[item.document]),
                                (*found.omissions, *held))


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
