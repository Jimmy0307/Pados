# SPDX-License-Identifier: AGPL-3.0-only
"""Ids of shared rows (evidence, pages, chunks) as one project sees them.

Two projects that imported the same bytes share those rows. If both saw the stored id, an id quoted in one project
would open in the other, which tells the reader that both hold the file. So a project sees the stored id combined with
its own membership in the version. The combination is its own inverse, and nothing has to be stored for it.
"""
from __future__ import annotations

import hashlib
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


def project_view_id(membership: UUID, stored: UUID) -> UUID:
    mask = int.from_bytes(hashlib.sha256(f"project-view:{membership}".encode()).digest()[:16], "big")
    return UUID(int=stored.int ^ mask)


def stored_evidence(session: Session, project: UUID, seen: UUID) -> UUID | None:
    """The stored evidence id behind an id this project was shown; None for every other id."""
    memberships = session.execute(text("SELECT id FROM corpus_project_document_versions WHERE project_id = :p"),
                                  {"p": project}).scalars().all()
    if not memberships:
        return None
    found = session.execute(text(
        "SELECT e.id FROM unnest(CAST(:m AS uuid[]), CAST(:e AS uuid[])) AS c(membership, evidence) "
        "JOIN corpus_evidence_spans e ON e.id = c.evidence JOIN corpus_project_document_versions m "
        "ON m.id = c.membership AND m.document_version_id = e.document_version_id WHERE m.project_id = :p"),
        {"p": project, "m": list(memberships), "e": [project_view_id(item, seen) for item in memberships]}).scalar()
    return UUID(str(found)) if found else None
