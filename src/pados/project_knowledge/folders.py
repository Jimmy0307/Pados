# SPDX-License-Identifier: AGPL-3.0-only
"""A folder of files chosen again and again: what is new, changed, unchanged or refused since the last time.

The caller sends names, sizes and SHA-256 digests, never a path of the computer. ``plan`` compares them with what this
project holds and remembers (``corpus_project_files``). It writes nothing; the files that need it are then imported one by
one through the normal import, which records the file in the transaction that stores the document. PADOS does not watch
the folder, and a file that is no longer in it is only listed: nothing is ever removed from here.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.associations import lock_project
from pados.enterprise.classification import DataClassification
from pados.project_knowledge import documents
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import MIB, format_of, safe_file_name

MAX_FILES, MAX_TOTAL_BYTES = 2000, 4096 * MIB
MAX_FOLDER, MAX_PATH = 100, 400
_DIGEST = re.compile(r"[0-9a-f]{64}")


class FileState(StrEnum):
    NEW = "NEW"
    CHANGED = "CHANGED"  # a new version of the document this file became before
    UNCHANGED = "UNCHANGED"
    OLDER = "OLDER"  # the content of an earlier version of the same document
    KNOWN = "KNOWN"  # the project already has this content under another name: it is only linked to the file
    COPY = "COPY"  # the same content as another file of the folder
    REFUSED = "REFUSED"


@dataclass(frozen=True)
class ListedFile:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class PlannedFile:
    path: str
    state: FileState
    document_id: UUID | None = None
    same_as: str | None = None
    code: str | None = None
    removed_before: bool = False
    classification: DataClassification | None = None  # of the document that gets a new version

    def view(self) -> dict[str, Any]:
        return {"path": self.path, "state": self.state.value, "same_as": self.same_as, "code": self.code,
                "document_id": str(self.document_id) if self.document_id else None, "removed_before": self.removed_before,
                "classification": self.classification.value if self.classification else None}


@dataclass(frozen=True)
class _Held:
    document: UUID
    latest: bool


@dataclass(frozen=True)
class _Known:
    """What the project knows: files of this folder, content it holds, and content a person removed."""

    files: Mapping[str, UUID]
    held: Mapping[str, _Held]
    removed: frozenset[str]


@dataclass
class _Seen:
    """``owners``: the one file of this listing that speaks for a document; ``content``: the first file with a digest."""

    owners: dict[UUID, str] = field(default_factory=dict)
    content: dict[str, str] = field(default_factory=dict)


def clean_folder(name: str) -> str:
    """The name under which a folder is remembered. It is a label, not a place on the computer."""
    try:
        cleaned = safe_file_name(name)
    except KnowledgeError:
        raise KnowledgeError("KNOWLEDGE_FOLDER_NAME_INVALID") from None
    if len(cleaned) > MAX_FOLDER:
        raise KnowledgeError("KNOWLEDGE_FOLDER_NAME_INVALID")
    return cleaned


def clean_path(path: str) -> str:
    """``sub/folder/name.ext`` below the chosen folder: relative, with ``/``, and without ``..``."""
    cleaned = unicodedata.normalize("NFC", path)
    if len(cleaned) > MAX_PATH:
        raise KnowledgeError("KNOWLEDGE_FILE_NAME_INVALID")
    for part in cleaned.split("/"):
        if safe_file_name(part) != part:
            raise KnowledgeError("KNOWLEDGE_FILE_NAME_INVALID")
    return cleaned


def _refusal(item: ListedFile) -> str | None:
    """The rules of the import that can be checked without the bytes."""
    try:
        path = clean_path(item.path)
        if any(part.startswith(".") for part in path.split("/")):
            return "KNOWLEDGE_FILE_HIDDEN"
        limit = format_of(path.rsplit("/", 1)[-1]).max_bytes
    except KnowledgeError as exc:
        return exc.code
    if item.size == 0:
        return "KNOWLEDGE_FILE_EMPTY"
    return "KNOWLEDGE_FILE_TOO_LARGE" if item.size > limit else None


def _known(session: Session, project: UUID, folder: str, hashes: Sequence[str]) -> _Known:
    files = {str(row[0]): UUID(str(row[1])) for row in session.execute(text(
        "SELECT path, project_document_id FROM corpus_project_files WHERE project_id = :p AND folder = :f"),
        {"p": project, "f": folder})}
    held = {str(row[0]): _Held(UUID(str(row[1])), bool(row[2])) for row in session.execute(text(
        "SELECT left(v.content_hash, 64), m.project_document_id, m.ordinal = (SELECT max(n.ordinal) FROM "
        "corpus_project_document_versions n WHERE n.project_document_id = m.project_document_id) "
        "FROM corpus_project_document_versions m JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "WHERE m.project_id = :p AND left(v.content_hash, 64) = ANY(:h) ORDER BY m.ordinal"), {"p": project, "h": list(hashes)})}
    removed = frozenset(str(item) for item in session.execute(text(
        "SELECT content_hash FROM corpus_project_removed_levels WHERE project_id = :p AND content_hash = ANY(:h)"),
        {"p": project, "h": list(hashes)}).scalars())
    return _Known(files, held, removed)


def _of_held(path: str, held: _Held, known: _Known, seen: _Seen) -> PlannedFile:
    owner = seen.owners.setdefault(held.document, path)
    if owner != path:
        return PlannedFile(path, FileState.COPY, held.document, same_as=owner)
    if known.files.get(path) != held.document:
        return PlannedFile(path, FileState.KNOWN, held.document)
    return PlannedFile(path, FileState.UNCHANGED if held.latest else FileState.OLDER, held.document)


def _judge(item: ListedFile, known: _Known, seen: _Seen) -> PlannedFile:
    if code := _refusal(item):
        return PlannedFile(item.path, FileState.REFUSED, code=code)
    path = clean_path(item.path)
    if held := known.held.get(item.sha256):
        return _of_held(path, held, known, seen)
    first = seen.content.setdefault(item.sha256, path)
    if first != path:
        return PlannedFile(path, FileState.COPY, same_as=first)
    if path in known.files:
        return PlannedFile(path, FileState.CHANGED, known.files[path])
    return PlannedFile(path, FileState.NEW, removed_before=item.sha256 in known.removed)


def _checked(files: Sequence[ListedFile]) -> list[ListedFile]:
    if not 1 <= len(files) <= MAX_FILES or sum(item.size for item in files) > MAX_TOTAL_BYTES:
        raise KnowledgeError("KNOWLEDGE_FOLDER_TOO_LARGE")
    if any(item.size < 0 or not _DIGEST.fullmatch(item.sha256) for item in files):
        raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
    if len({unicodedata.normalize("NFC", item.path) for item in files}) != len(files):
        raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
    return sorted(files, key=lambda item: item.path)


def _planned(session: Session, project: UUID, folder: str,
             files: Sequence[ListedFile]) -> tuple[list[PlannedFile], _Known]:
    listed = _checked(files)
    known = _known(session, project, folder, [item.sha256 for item in listed])
    here = {unicodedata.normalize("NFC", item.path): item for item in listed}
    seen = _Seen()
    for path, document in sorted(known.files.items()):  # a file that is still here goes on speaking for its document,
        held = known.held.get(here[path].sha256) if path in here else None
        if path in here and (held is None or held.document == document):  # unless it now holds another one's content
            seen.owners.setdefault(document, path)
    return [_judge(item, known, seen) for item in listed], known


def _with_levels(session: Session, project: UUID, floor: DataClassification,
                 planned: Sequence[PlannedFile]) -> list[PlannedFile]:
    changed = [item.document_id for item in planned if item.state is FileState.CHANGED and item.document_id]
    known = {key: effective(floor, level) for key, level in documents.levels(session, project, identities=changed, hashes=[])}
    return [replace(item, classification=known.get(str(item.document_id))) if item.state is FileState.CHANGED else item
            for item in planned]


def plan(session: Session, project: UUID, floor: DataClassification, folder: str,
         files: Sequence[ListedFile]) -> dict[str, Any]:
    name = clean_folder(folder)
    compared, known = _planned(session, project, name, files)
    planned = _with_levels(session, project, floor, compared)
    here = {unicodedata.normalize("NFC", item.path) for item in files}
    spoken = {item.document_id for item in planned if item.state is not FileState.REFUSED and item.document_id}
    counts = {state.value: sum(1 for item in planned if item.state is state) for state in FileState}
    return {"folder": name, "known_folder": bool(known.files), "files": [item.view() for item in planned],
            "counts": counts,
            "gone": [{"path": path, "document_id": str(document)} for path, document in sorted(known.files.items())
                     if path not in here and document not in spoken]}


def record(session: Session, project: UUID, folder: str, path: str, document: UUID) -> None:
    """This file is this document from now on. One document has one file in a folder: a renamed file takes over."""
    session.execute(text("DELETE FROM corpus_project_files WHERE project_id = :p AND folder = :f "
                         "AND project_document_id = :d AND path <> :n"),
                    {"p": project, "f": folder, "d": document, "n": path})
    session.execute(text(
        "INSERT INTO corpus_project_files(project_id, folder, path, project_document_id) VALUES (:p, :f, :n, :d) "
        "ON CONFLICT (project_id, folder, path) DO UPDATE SET project_document_id = excluded.project_document_id, "
        "recorded_at = now()"), {"p": project, "f": folder, "n": path, "d": document})


def link_known(session: Session, project: UUID, folder: str, files: Sequence[ListedFile]) -> int:
    """Connect files whose content the project already has, for example after a file was renamed. Returns how many."""
    name = clean_folder(folder)
    lock_project(session, project, "folder")
    planned, _ = _planned(session, project, name, files)
    known = [item for item in planned if item.state is FileState.KNOWN and item.document_id]
    for item in known:
        if item.document_id:
            record(session, project, name, item.path, item.document_id)
    return len(known)


def effective(floor: DataClassification, recorded: DataClassification) -> DataClassification:
    return floor if floor.rank > recorded.rank else recorded


def level_for(floor: DataClassification, recorded: DataClassification, chosen: DataClassification | None) -> DataClassification:
    """A new version keeps the level of its document. A stricter choice is not dropped in silence, because the level
    decides where the text may go: the person raises the document first, or sends the file with the document's level."""
    if chosen and chosen.rank > effective(floor, recorded).rank:
        raise KnowledgeError("KNOWLEDGE_CLASSIFICATION_CONFLICT")
    return recorded


def target_of(session: Session, project: UUID, folder: str, path: str) -> UUID | None:
    """The document this file became before, whatever the caller believes."""
    found = session.execute(text("SELECT project_document_id FROM corpus_project_files WHERE project_id = :p "
                                 "AND folder = :f AND path = :n"), {"p": project, "f": folder, "n": path}).scalar()
    return UUID(str(found)) if found else None
