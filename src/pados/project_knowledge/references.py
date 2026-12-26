# SPDX-License-Identifier: AGPL-3.0-only
"""Where the rest of PADOS names a document version: citations of answers, inputs of work, results, decisions, memory.

Those records are in the operational database and hold ids in text and JSON of many tables, now and in later versions. So
no list of tables is kept here: every text and JSON column is searched. A version is named by the id of one of its evidence
passages, by the digest of its file, or by its document id with its number in one JSON object. The payloads of results are
files, so the stored objects and the evidence of jobs are read too; there, a document id keeps every version of it. It is
better to keep a version for a mention that means nothing than to delete one that a result was made from.

An evidence id and a document id belong to one project, so they count wherever they are. A digest is the same for everybody
who has the file: it counts only in records and files of the asking project. Otherwise a project could see from the list of
versions that stay what another project holds. The other project loses nothing: its own versions refer to the content, and
content goes with the last of them (``removal.purge_unused``).
"""
from __future__ import annotations

import os
import re
import stat
import time
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pados.project_knowledge.errors import KnowledgeError

SCAN_SECONDS: Final = 60
_NAMES = r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-fA-F]{64})"
_IN_FILES: Final = re.compile(_NAMES.encode())
_DIGEST: Final = re.compile(r"[0-9a-f]{64}")
_OPEN: Final = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
_BLOCK, _LONGEST = 4 * 1024 * 1024, 64
_COLUMNS = """
SELECT c.table_name, c.column_name, c.data_type = 'jsonb' FROM information_schema.columns c
JOIN information_schema.tables t USING (table_schema, table_name)
WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.table_name NOT LIKE 'corpus\\_%'
  AND (c.data_type IN ('text', 'character varying', 'json', 'jsonb') OR c.data_type = 'ARRAY')
ORDER BY 1, 2
"""
_WITH_PROJECT = ("SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
                 "AND column_name = 'project_id'")
_PARENTS = """
SELECT child.relname, parent.relname,
       (SELECT array_agg(CAST(a.attname AS text) ORDER BY k.place) FROM unnest(c.conkey) WITH ORDINALITY k(number, place)
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.number),
       (SELECT array_agg(CAST(a.attname AS text) ORDER BY k.place) FROM unnest(c.confkey) WITH ORDINALITY k(number, place)
        JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.number)
FROM pg_constraint c JOIN pg_class child ON child.oid = c.conrelid JOIN pg_class parent ON parent.oid = c.confrelid
WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace ORDER BY 1, 2, c.conname
"""


@dataclass(frozen=True)
class InDatabase:
    """``found``: wanted names. ``digests`` and ``jobs``: what the project's own records name, to know its files."""

    found: set[str]
    digests: set[str]
    jobs: set[str]


@dataclass(frozen=True)
class _Tables:
    with_project: frozenset[str]
    parents: Mapping[str, Sequence[tuple[str, Sequence[str], Sequence[str]]]]  # child -> (parent, columns, its columns)

    def owned(self, table: str, seen: frozenset[str] = frozenset()) -> str | None:
        """The condition for "this row belongs to :project", by its own column or through its parents."""
        if table == "projects":
            return "id::text = :project"
        if table in self.with_project:
            return "project_id::text = :project"
        found = []
        for parent, columns, keys in self.parents.get(table, ()):
            above = None if parent in seen else self.owned(parent, seen | {table})
            if above:
                found.append(f"({', '.join(map(_quoted, columns))}) IN "
                             f"(SELECT {', '.join(map(_quoted, keys))} FROM {_quoted(parent)} WHERE {above})")
        return " OR ".join(found) or None

def pair(document_id: str, version: int) -> str:
    return f"{document_id}@{version}"


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def is_digest(name: str) -> bool:
    return _DIGEST.fullmatch(name) is not None


def _tables(session: Session) -> _Tables:
    parents: dict[str, list[tuple[str, Sequence[str], Sequence[str]]]] = {}
    for child, parent, columns, keys in session.execute(text(_PARENTS)):
        parents.setdefault(str(child), []).append((str(parent), columns, keys))
    return _Tables(frozenset(session.execute(text(_WITH_PROJECT)).scalars()), parents)


def _in_table(session: Session, table: str, columns: Sequence[tuple[str, bool]], owned: str | None,
              project: UUID) -> tuple[set[str], set[str]]:
    """(every id and digest of the table, ``pair`` too; the digests in rows of the project)"""
    body = ", ".join(f"{_quoted(name)}::text" for name, _ in columns)
    everywhere, own = set(), set()
    for name, is_own in session.execute(text(
            f"SELECT DISTINCT lower(hit[1]), rows.own FROM (SELECT concat_ws(' ', {body}) AS body, "
            f"coalesce({owned or 'false'}, false) AS own FROM {_quoted(table)}) rows "
            "CROSS JOIN LATERAL regexp_matches(rows.body, :names, 'g') AS hit"),
            {"names": _NAMES, **({"project": str(project)} if owned else {})}):
        if not is_digest(name):
            everywhere.add(str(name))
        elif is_own:
            own.add(str(name))
    for column in (name for name, is_jsonb in columns if is_jsonb):
        everywhere |= {pair(str(row[0]).lower(), row[1]) for row in session.execute(text(
            "SELECT DISTINCT item ->> 'document_id', item ->> 'version' FROM "
            f"{_quoted(table)} CROSS JOIN LATERAL jsonb_path_query({_quoted(column)}, "
            "'$.** ? (exists (@.document_id) && exists (@.version))') AS item"))}
    return everywhere, own


def mentioned(session: Session, project: UUID, wanted: Collection[str]) -> InDatabase:
    """Which of the wanted names (ids, digests, ``pair``) this database holds. An incomplete search is an error, not a no."""
    if not wanted:
        return InDatabase(set(), set(), set())
    found: set[str] = set()
    digests: set[str] = set()
    columns: dict[str, list[tuple[str, bool]]] = {}
    try:
        session.execute(text(f"SET LOCAL statement_timeout = '{SCAN_SECONDS}s'"))
        tables = _tables(session)
        for table, column, is_jsonb in session.execute(text(_COLUMNS)):
            columns.setdefault(str(table), []).append((str(column), bool(is_jsonb)))
        for table, own_columns in columns.items():
            everywhere, own = _in_table(session, table, own_columns, tables.owned(table), project)
            found |= everywhere & set(wanted)
            digests |= own
        jobs = {str(row) for row in session.execute(text(
            "SELECT id FROM worker_jobs WHERE project_id::text = :project"), {"project": str(project)}).scalars()
        } if "worker_jobs" in tables.with_project else set()
    except DBAPIError:
        raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN") from None
    return InDatabase(found | (digests & set(wanted)), digests, jobs)


def _files(roots: Iterable[Path]) -> Iterator[tuple[Path, set[str]]]:
    """Each file with the names that tell whose it is: the folder of its job, or its digest in the object store. PADOS
    puts no links there, so a link is not followed, and what it hides makes the search incomplete. A root may be one."""
    def unreadable(_: OSError) -> None:
        raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")

    for root in roots:
        if root.is_dir():
            for folder, inner, names in os.walk(root, followlinks=False, onerror=unreadable):
                if any(Path(folder, name).is_symlink() or Path(folder, name).is_junction() for name in inner):
                    raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
                for path in (Path(folder, name) for name in names):
                    yield path, {path.relative_to(root).parts[0].lower(), path.name.lower()}


def _blocks(path: Path) -> Iterator[bytes]:
    """The file in blocks that overlap by one name, so that none is cut in two. Only a plain file is opened, and only
    the one that was looked at: a link, or a pipe that never ends, is not read."""
    listed = path.lstat()
    if not stat.S_ISREG(listed.st_mode):
        raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
    with os.fdopen(os.open(path, _OPEN), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (listed.st_dev, listed.st_ino):
            raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
        tail = b""
        while block := stream.read(_BLOCK):
            yield tail + block
            tail = (tail + block)[-_LONGEST:]


def places_in_files(roots: Iterable[Path], wanted: Collection[str]) -> dict[str, set[str]]:
    """Like ``mentioned``, for the files below ``roots``: wanted name -> the names that tell whose files hold it."""
    names: dict[str, set[str]] = {}
    for item in wanted:
        names.setdefault(item.split("@", 1)[0], set()).add(item)
    found: dict[str, set[str]] = {}
    until = time.monotonic() + SCAN_SECONDS
    for path, places in _files(roots) if names else ():
        try:
            for block in _blocks(path):
                if time.monotonic() > until:
                    raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
                for match in _IN_FILES.finditer(block):
                    for item in names.get(match[1].decode("ascii").lower(), ()):
                        found.setdefault(item, set()).update(places)
        except FileNotFoundError:
            continue  # removed since it was listed
        except OSError:
            raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN") from None
    return found
