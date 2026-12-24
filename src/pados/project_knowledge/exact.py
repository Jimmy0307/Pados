# SPDX-License-Identifier: AGPL-3.0-only
"""One exact version of a project document with all its text, for work that names it (``pados.work_kinds.inputs``).

The original file is not kept after an import, so the text is what the import read, unit by unit with its anchors.
``text_sha256`` covers that text; ``sha256`` is the digest of the original file. ``source`` is the unit as it is in the file:
its cells with row, column and type, or its lines with their white space. It is None for other formats and for a version that
this project imported with an earlier parser (another project's new import of the same file must not show here).
``source_sha256`` covers it with the name of the sheet and the place of every unit, and is None when a unit has none.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.project_knowledge.documents import SOURCE_KEY, _anchor, _digest, association, base_name
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import parser_version
from pados.project_knowledge.formats import format_label

_UNITS = """
    SELECT x.page_number, x.section, x.normalized_text, x.text_content, x.anchor FROM corpus_pages x
    WHERE x.document_version_id = :v ORDER BY x.page_number"""


def _source(unit: Any) -> Any:
    stored = (unit["anchor"] or {}).get(SOURCE_KEY)
    if not isinstance(stored, int):
        return stored
    start, end = unit["anchor"]["line_start"], unit["anchor"]["line_end"]
    lines = [*[""] * stored, *str(unit["text_content"]).split("\n")]
    return "\n".join([*lines, *[""] * (end - start + 1 - len(lines))])


def _digest_of(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=True).encode("ascii")).hexdigest()


def exact_version(session: Session, project: UUID, document_id: UUID, ordinal: int) -> dict[str, Any]:
    row = association(session, project, document_id)
    version = session.execute(text(
        "SELECT m.file_name, m.document_version_id, m.parser_version, m.warnings, v.content_hash, v.mime_type FROM corpus_project_document_versions m "
        "JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "WHERE m.project_id = :p AND m.project_document_id = :d AND m.ordinal = :o"),
        {"p": project, "d": document_id, "o": ordinal}).mappings().first()
    digest = _digest(version["content_hash"]) if version is not None else None
    if version is None or digest is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    current = parser_version(str(version["mime_type"]))
    units = [{"number": int(unit["page_number"]), "anchor": _anchor(unit), "section": unit["section"],
              "text": str(unit["normalized_text"]),
              "source": _source(unit) if version["parser_version"] == current else None}
             for unit in session.execute(text(_UNITS), {"v": version["document_version_id"]}).mappings()]
    name = base_name(version["file_name"])
    whole = bool(units) and all(unit["source"] is not None for unit in units)
    return {"document_id": str(document_id), "version": ordinal, "title": row["title_override"] or row["title"],
            "file_name": name, "format": format_label(name), "sha256": digest,
            "text_sha256": _digest_of([[unit["number"], unit["text"]] for unit in units]),
            "source_sha256": _digest_of([[unit["number"], unit["anchor"], unit["source"]] for unit in units]) if whole else None,
            "warnings": [str(item) for item in version["warnings"] or ()],
            "characters": sum(len(unit["text"]) for unit in units), "classification": row["classification"],
            "units": units}
