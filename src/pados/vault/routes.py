# SPDX-License-Identifier: AGPL-3.0-only
"""``/control/projects/{project_id}/vault``: the Obsidian copy of one project, behind the ``control_auth`` of the API.

SESSION SCOPES (enforced by ``pados.identity.scopes``):
  GET  vault, vault/archive, vault/preview  -> allowed for sessions: what the session can read already, and nothing written
  POST vault/import                         -> allowed: creates candidates, proposed decisions and work requests only
  POST vault/export                         -> control token only: writes files on this computer

The folder comes from the operator's configuration (``PADOS_OBSIDIAN_VAULT``), never from a request.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, Request, Response
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError
from pados.enterprise.classification import DataClassification, parse_classification
from pados.memory_desk.routes import actor_of
from pados.operability.errors import PadosError
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.service import KnowledgeService
from pados.vault import archive, folder, paths, proposals
from pados.vault.snapshot import ROWS_MAX, DocumentIndex, Snapshot, read_project
from pados.work_management.routes import run

SessionFactory = Callable[[Any], AbstractContextManager[Session]]
BASE = "/control/projects/{project_id}/vault"
_PAGE = 100


@dataclass(frozen=True)
class VaultDesk:
    settings: Any
    session_scope: SessionFactory
    knowledge: KnowledgeService

    def ceiling(self) -> DataClassification:
        try:
            return parse_classification(self.settings.obsidian_max_classification)
        except ValueError as exc:
            raise ProductControlError("VAULT_CLASSIFICATION_INVALID", 409) from exc

    def root(self) -> Path:
        return paths.vault_root(str(self.settings.obsidian_vault))

    def documents(self, project_id: str) -> DocumentIndex:
        """The document list, or its absence with the reason: notes are still useful without a knowledge database."""
        found: list[dict[str, Any]] = []
        try:
            while True:
                page = self.knowledge.list_documents(project_id, archived=False, limit=_PAGE, offset=len(found))
                found += page["documents"]
                if not page["documents"] or len(found) >= min(int(page["total"]), ROWS_MAX):
                    return DocumentIndex(tuple(found), int(page["total"]))
        except KnowledgeError as exc:
            return DocumentIndex(unavailable=exc.code)
        except PadosError as exc:
            return DocumentIndex(unavailable=str(exc.code))

    def snapshot(self, project_id: str) -> Snapshot:
        ceiling, index = self.ceiling(), self.documents(project_id)
        with self.session_scope(self.settings) as session:
            return read_project(session, project_id, ceiling, index)

    def status(self, project_id: str) -> dict[str, Any]:
        """Whether a vault is configured, and what the last export of this project left there."""
        base = {"max_classification": self.ceiling().value, "setting": "PADOS_OBSIDIAN_VAULT"}
        try:
            root = self.root()
        except ProductControlError as exc:
            return {**base, "state": exc.code, "vault": None, "folder": None, "exported_at": None, "notes": 0}
        listing = folder.read_listing(root, project_id, "")
        return {**base, "state": "READY", "vault": root.name, "exported_at": listing.exported_at or None,
                "folder": f"{paths.ROOT}/{listing.folder}" if listing.folder else None, "notes": len(listing.entries)}

    def preview(self, project_id: str) -> list[proposals.Edit]:
        root, snapshot = self.root(), self.snapshot(project_id)
        with self.session_scope(self.settings) as session:
            return proposals.preview(session, root, snapshot)

    def export(self, project_id: str) -> dict[str, Any]:
        root = self.root()
        taken = proposals.taken(self.preview(project_id))
        return folder.as_json(folder.export(root, self.snapshot(project_id), taken=taken))

    def apply(self, project_id: str, wanted: proposals.ApplyRequest, actor: str) -> list[dict[str, Any]]:
        root, snapshot = self.root(), self.snapshot(project_id)
        with self.session_scope(self.settings) as session:
            return proposals.apply(session, root, snapshot, wanted.items, actor=actor)


def _guarded(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """A full disk or a locked file is a refusal with a code; its message would name a folder of this computer."""
    def _files() -> dict[str, Any]:
        try:
            return handler()
        except OSError as exc:
            raise ProductControlError("VAULT_FILES_UNAVAILABLE", 503) from exc

    return run(_files)


def register_vault_routes(app: FastAPI, settings: Any, *, control_auth: Any, session_scope: SessionFactory,
                          knowledge: KnowledgeService) -> None:
    desk = VaultDesk(settings, session_scope, knowledge)
    ControlAuth = Annotated[None, control_auth]

    @app.get(BASE)
    def vault_status(project_id: UUID, _: ControlAuth) -> object:
        return _guarded(lambda: {"vault": desk.status(str(project_id))})

    @app.get(BASE + "/archive")
    def vault_archive(project_id: UUID, _: ControlAuth) -> object:
        made = _guarded(lambda: {"zip": archive.build(desk.snapshot(str(project_id)))})
        return Response(made["zip"], media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="pados-notes-{str(project_id)[:8]}.zip"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get(BASE + "/preview")
    def vault_preview(project_id: UUID, _: ControlAuth) -> object:
        def _preview() -> dict[str, Any]:
            edits = desk.preview(str(project_id))
            return {"edits": [proposals.as_json(item) for item in edits],
                    "counts": dict(Counter(item.status for item in edits))}

        return _guarded(_preview)

    @app.post(BASE + "/import")
    def vault_import(project_id: UUID, payload: proposals.ApplyRequest, request: Request, _: ControlAuth) -> object:
        return _guarded(lambda: {"proposals": desk.apply(str(project_id), payload, actor_of(request))})

    @app.post(BASE + "/export")
    def vault_export(project_id: UUID, _: ControlAuth) -> object:
        return _guarded(lambda: {"export": desk.export(str(project_id))})
