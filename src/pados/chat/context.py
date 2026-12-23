# SPDX-License-Identifier: AGPL-3.0-only
"""The port through which a conversation gets project text, and its first source: the project's Markdown files.

``ContextSource`` is deliberately small so that another retrieval (the knowledge corpus) can take its place. A source
returns passages and says what it left out; it never returns an instruction and never decides who may read what.
Whatever it returns is untrusted text to the model and evidence to the reader.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Protocol

from pados.chat.key_like import is_key_like
from pados.control import project_documents
from pados.control.product_errors import ProductControlError
from pados.enterprise.classification import DataClassification
from pados.runtime_plane.tokens import estimate_tokens

OFF, SELECTED, SEARCH = "OFF", "SELECTED", "SEARCH"
MAX_CHUNK_LINES = 40
MAX_CHUNK_CHARS = 2400
OVER_BUDGET, NOT_RELEVANT, UNREADABLE = "OVER_BUDGET", "NOT_RELEVANT", "UNREADABLE"
KEY_LIKE_TEXT = "KEY_LIKE_TEXT"
SOURCE_OVERHEAD = 40  # tokens of the frame around one passage
_WORD = re.compile(r"[a-z0-9_]{2,}")
_WIDE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+")


@dataclass(frozen=True)
class ContextRequest:
    project_id: str
    question: str
    mode: str  # SELECTED: only ``documents``; SEARCH: the best matching passages of the whole project
    documents: tuple[str, ...]
    max_tokens: int
    classification: DataClassification  # what the chosen model is authorized for: nothing above it may be returned
    earlier: str = ""  # the person's question before this one: "and the second one?" means nothing alone
    knowledge_documents: tuple[str, ...] = ()  # SELECTED: ids of documents of the knowledge base


@dataclass(frozen=True)
class Passage:
    """A piece of one document, exactly as it was read. ``sha256`` is of the whole document.

    A passage of the knowledge base has a ``place`` (page, cells, JSON path) instead of lines, and names its evidence.
    """

    document: str
    sha256: str
    first_line: int
    last_line: int
    text: str
    place: str | None = None
    document_id: str | None = None
    evidence_id: str | None = None

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


@dataclass(frozen=True)
class Omission:
    document: str
    reason: str


@dataclass(frozen=True)
class RetrievedContext:
    passages: tuple[Passage, ...] = ()
    omissions: tuple[Omission, ...] = ()  # a document that is partly or wholly left out


class ContextSource(Protocol):
    def retrieve(self, request: ContextRequest) -> RetrievedContext: ...

    def still_allowed(self, project_id: str, sources: Sequence[Mapping[str, Any]],
                      classification: DataClassification) -> list[bool]:
        """For each source an earlier answer used, as it was recorded: may text that repeats it be sent now?"""
        ...


def split_passages(document: str, sha256: str, content: str) -> list[Passage]:
    """Cut at headings and at a fixed size, by whole lines, so that a citation can name the lines."""
    passages: list[Passage] = []
    lines: list[str] = []
    first = 1

    def close(next_line: int) -> None:
        nonlocal lines, first
        if any(line.strip() for line in lines):
            passages.append(Passage(document, sha256, first, next_line - 1, "\n".join(lines)))
        lines, first = [], next_line

    for number, line in enumerate(content.splitlines(), start=1):
        size = sum(len(item) for item in lines)
        if lines and (line.startswith("#") or len(lines) >= MAX_CHUNK_LINES or size + len(line) > MAX_CHUNK_CHARS):
            close(number)
        lines.append(line[:MAX_CHUNK_CHARS])
    close(len(content.splitlines()) + 1)
    return passages


def terms(value: str) -> frozenset[str]:
    """Words, and pairs of characters for text without spaces between words."""
    lowered = value.lower()
    pairs = {run[i:i + 2] for run in _WIDE.findall(lowered) for i in range(max(1, len(run) - 1))}
    return frozenset(_WORD.findall(lowered)) | pairs


def _choose(passages: list[Passage], request: ContextRequest) -> set[int]:
    """Indexes of the passages that fit: all of them if possible, otherwise the best matches first."""
    if request.mode == SELECTED and sum(item.tokens for item in passages) <= request.max_tokens:
        return set(range(len(passages)))
    wanted, before = terms(request.question), terms(request.earlier)
    held = [terms(f"{item.document}\n{item.text}") for item in passages]
    scored = [(2 * len(wanted & found) + len((before - wanted) & found), index) for index, found in enumerate(held)]
    if request.mode == SEARCH:
        scored = [item for item in scored if item[0] > 0]
    chosen, left = set(), request.max_tokens
    for _, index in sorted(scored, key=lambda item: (-item[0], item[1])):
        if passages[index].tokens <= left:
            chosen.add(index)
            left -= passages[index].tokens
    return chosen


def _join(passages: Iterable[Passage]) -> tuple[Passage, ...]:
    """Neighbouring pieces of one document become one source."""
    joined: list[Passage] = []
    for item in passages:
        last = joined[-1] if joined else None
        if last is not None and last.document == item.document and last.last_line + 1 == item.first_line:
            joined[-1] = Passage(last.document, last.sha256, last.first_line, item.last_line, f"{last.text}\n{item.text}")
        else:
            joined.append(item)
    return tuple(joined)


class ProjectMarkdownSource:
    """The ``.md`` files of the project folder, read through the same bounded, link-free path as the Files page."""

    def __init__(self, root_path: Callable[[str], str]) -> None:
        self._root_path = root_path

    def retrieve(self, request: ContextRequest) -> RetrievedContext:
        if request.mode == OFF or request.max_tokens <= 0:
            return RetrievedContext()
        root = project_documents.resolve_project_root(self._root_path(request.project_id), "")
        names = request.documents if request.mode == SELECTED else tuple(
            item["path"] for item in project_documents.list_documents(root)["documents"])
        passages: list[Passage] = []
        omissions: list[Omission] = []
        for name in dict.fromkeys(names):
            found = self._read(root, name)
            passages += found if isinstance(found, list) else []
            omissions += [found] if isinstance(found, Omission) else []
        chosen = _choose(passages, request)
        left_out = dict.fromkeys(item.document for index, item in enumerate(passages) if index not in chosen)
        if request.mode == SELECTED:  # in a search, a document without a match is not a truncation
            omissions += [Omission(name, OVER_BUDGET) for name in left_out]
        return RetrievedContext(_join(item for index, item in enumerate(passages) if index in chosen), tuple(omissions))

    def still_allowed(self, project_id: str, sources: Sequence[Mapping[str, Any]],
                      classification: DataClassification) -> list[bool]:
        """Files have the project's own level. A knowledge document cannot be checked here, so it is refused."""
        return [item.get("document_id") is None for item in sources]

    @staticmethod
    def _read(root: project_documents.ProjectRoot, name: str) -> list[Passage] | Omission:
        try:
            relative = PurePosixPath(name)
            if relative.is_absolute() or ".." in relative.parts or "\\" in name or not name.lower().endswith(".md") \
                    or any(part.startswith(".") for part in relative.parts):
                return Omission(name, UNREADABLE)
            found = project_documents.read_document(root, relative)
        except (ProductControlError, OSError, ValueError):
            return Omission(name, UNREADABLE)
        if is_key_like(found["content"]):
            return Omission(name, KEY_LIKE_TEXT)
        return split_passages(name, found["sha256"], found["content"])
