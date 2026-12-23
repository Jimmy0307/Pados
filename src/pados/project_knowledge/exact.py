# SPDX-License-Identifier: AGPL-3.0-only
"""One exact version of a project document with all its text, for work that names it (``pados.work_kinds.inputs``).

The original file is not kept after an import, so the text is what the import read, unit by unit with its anchors.
``text_sha256`` covers that text; ``sha256`` is the digest of the original file.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.project_knowledge.documents import _anchor, _digest, association, base_name
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import format_label

_UNITS = """
    SELECT x.page_number, x.section, x.normalized_text, x.anchor FROM corpus_pages x
    WHERE x.document_version_id = :v ORDER BY x.page_number"""


def exact_version(session: Session, project: UUID, document_id: UUID, ordinal: int) -> dict[str, Any]:
    row = association(session, project, document_id)
    version = session.execute(text(
        "SELECT m.file_name, m.document_version_id, v.content_hash FROM corpus_project_document_versions m "
        "JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "WHERE m.project_id = :p AND m.project_document_id = :d AND m.ordinal = :o"),
        {"p": project, "d": document_id, "o": ordinal}).mappings().first()
    digest = _digest(version["content_hash"]) if version is not None else None
    if version is None or digest is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    units = [{"number": int(unit["page_number"]), "anchor": _anchor(unit), "section": unit["section"],
              "text": str(unit["normalized_text"])}
             for unit in session.execute(text(_UNITS), {"v": version["document_version_id"]}).mappings()]
    name = base_name(version["file_name"])
    covered = json.dumps([[unit["number"], unit["text"]] for unit in units], ensure_ascii=True)
    return {"document_id": str(document_id), "version": ordinal, "title": row["title_override"] or row["title"],
            "file_name": name, "format": format_label(name), "sha256": digest,
            "text_sha256": hashlib.sha256(covered.encode("ascii")).hexdigest(),
            "characters": sum(len(unit["text"]) for unit in units), "classification": row["classification"],
            "units": units}
