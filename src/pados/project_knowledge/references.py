# SPDX-License-Identifier: AGPL-3.0-only
"""Where the rest of PADOS names a document version: citations of answers, inputs of work, results, decisions, memory.

Those records are in the operational database and hold ids in text and JSON of many tables, now and in later versions. So
no list of tables is kept here: every text and JSON column is searched. A version is named by the id of one of its evidence
passages, by the digest of its file, or by its document id with its number in one JSON object. The payloads of results are
files, so the stored objects and the evidence of jobs are read too; there, a document id keeps every version of it. It is
better to keep a version for a mention that means nothing than to delete one that a result was made from.
"""
from __future__ import annotations

import os
import re
import time
from collections.abc import Collection, Iterable, Iterator
from pathlib import Path
from typing import Final

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pados.project_knowledge.errors import KnowledgeError

SCAN_SECONDS: Final = 60
_NAMES = r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-fA-F]{64})"
_IN_FILES: Final = re.compile(_NAMES.encode())
_BLOCK, _LONGEST = 4 * 1024 * 1024, 64
_COLUMNS = """
SELECT c.table_name, c.column_name, c.data_type = 'jsonb' FROM information_schema.columns c
JOIN information_schema.tables t USING (table_schema, table_name)
WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.table_name NOT LIKE 'corpus\\_%'
  AND (c.data_type IN ('text', 'character varying', 'json', 'jsonb') OR c.data_type = 'ARRAY')
ORDER BY 1, 2
"""


def pair(document_id: str, version: int) -> str:
    return f"{document_id}@{version}"


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def mentioned(session: Session, wanted: Collection[str]) -> set[str]:
    """Which of the wanted names (ids, digests, ``pair``) occur anywhere. An incomplete search is an error, not a no."""
    if not wanted:
        return set()
    found: set[str] = set()
    tables: dict[str, list[tuple[str, bool]]] = {}
    try:
        session.execute(text(f"SET LOCAL statement_timeout = '{SCAN_SECONDS}s'"))
        for table, column, is_jsonb in session.execute(text(_COLUMNS)):
            tables.setdefault(str(table), []).append((str(column), bool(is_jsonb)))
        for table, columns in tables.items():
            body = ", ".join(f"{_quoted(name)}::text" for name, _ in columns)
            found |= {str(row[0]) for row in session.execute(text(
                f"SELECT DISTINCT lower(hit[1]) FROM (SELECT concat_ws(' ', {body}) AS body FROM {_quoted(table)}) rows "
                "CROSS JOIN LATERAL regexp_matches(rows.body, :names, 'g') AS hit"), {"names": _NAMES})} & set(wanted)
            for name in (name for name, is_jsonb in columns if is_jsonb):
                found |= {pair(str(row[0]).lower(), row[1]) for row in session.execute(text(
                    "SELECT DISTINCT item ->> 'document_id', item ->> 'version' FROM "
                    f"{_quoted(table)} CROSS JOIN LATERAL jsonb_path_query({_quoted(name)}, "
                    "'$.** ? (exists (@.document_id) && exists (@.version))') AS item"))} & set(wanted)
    except DBAPIError:
        raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN") from None
    return found


def _files(roots: Iterable[Path]) -> Iterator[Path]:
    def unreadable(_: OSError) -> None:
        raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")

    for root in roots:
        if root.is_dir():
            for folder, _, names in os.walk(root, followlinks=False, onerror=unreadable):
                yield from (Path(folder, name) for name in names)


def _blocks(path: Path) -> Iterator[bytes]:
    """The file in blocks that overlap by one name, so that none is cut in two."""
    with path.open("rb") as stream:
        tail = b""
        while block := stream.read(_BLOCK):
            yield tail + block
            tail = (tail + block)[-_LONGEST:]


def mentioned_in_files(roots: Iterable[Path], wanted: Collection[str]) -> set[str]:
    """Like ``mentioned``, for the files below ``roots``."""
    names: dict[str, set[str]] = {}
    for item in wanted:
        names.setdefault(item.split("@", 1)[0], set()).add(item)
    found: set[str] = set()
    until = time.monotonic() + SCAN_SECONDS
    for path in _files(roots) if names else ():
        try:
            for block in _blocks(path):
                if time.monotonic() > until:
                    raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
                for match in _IN_FILES.finditer(block):
                    found |= names.get(match[1].decode("ascii").lower(), set())
        except FileNotFoundError:
            continue  # removed since it was listed
        except OSError:
            raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN") from None
    return found
