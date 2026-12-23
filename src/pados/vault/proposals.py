# SPDX-License-Identifier: AGPL-3.0-only
"""Edits made in Obsidian, as proposals.

``preview`` reads the project's folder of the vault and changes nothing. It finds the texts a person edited in PADOS's
notes and new notes in ``Inbox``. ``apply`` turns the ones the person chose, exactly as previewed, into

* an edited memory             -> a candidate memory that replaces it once it is confirmed
* an edited decision           -> a proposed decision
* an edited goal or task       -> a work request that holds the wanted text (goals and tasks change on their own page)
* an Inbox note                -> a candidate memory, a proposed decision or a work request, as its ``type`` says

all through the services the web pages use. If the record changed in PADOS after the export, the edit is a CONFLICT and
is not imported. Importing the same file again gives the same proposal. The vault itself is only read.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control.product_errors import ProductControlError
from pados.memory_desk import changes
from pados.vault import folder, paths
from pados.vault.notes import Record, digest, normalized, parse
from pados.vault.snapshot import Snapshot
from pados.work_management.common import clean_text, rows

INBOX_MAX = 200
APPLY_MAX = 50
_TEXT_MAX = 6000
_BODY_MAX = 7000  # a work request body has room for this and its introduction
_HEAD = re.compile(r"([a-z_]{1,20}):[ \t]*(.{0,400})")
_TARGETS = {"memory": "MEMORY_CANDIDATE", "decision": "PROPOSED_DECISION", "goal": "WORK_REQUEST", "task": "WORK_REQUEST"}
_INBOX = {"note": "MEMORY_CANDIDATE", "decision": "PROPOSED_DECISION", "work_request": "WORK_REQUEST"}


@dataclass(frozen=True)
class TextChange:
    name: str
    before: str
    after: str


@dataclass(frozen=True)
class Edit:
    path: str
    sha256: str  # of the part that would be imported
    title: str
    target: str  # MEMORY_CANDIDATE, PROPOSED_DECISION, WORK_REQUEST, NONE
    status: str  # READY, CONFLICT, IMPORTED, NO_TEXT_CHANGE, UNREADABLE, INVALID
    changes: tuple[TextChange, ...] = ()
    reason: str = ""
    key: str = ""
    memory_id: str | None = None  # the memory in force that an accepted proposal replaces

    @property
    def texts(self) -> dict[str, str]:
        return {item.name: item.after for item in self.changes}


class Chosen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    path: str = Field(min_length=1, max_length=600)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    items: list[Chosen] = Field(min_length=1, max_length=APPLY_MAX)


def operation_key(project_id: str, edit: Edit) -> str:
    return f"vault:{project_id}:{digest(edit.path + chr(10) + edit.sha256)}"


def _edited(record: Record, entry: folder.Entry, content: str | None) -> Edit | None:
    parsed = parse(content) if content is not None else None
    base = Edit(entry.path, "", record.title, _TARGETS.get(record.kind, "NONE"), "UNREADABLE", key=record.key)
    if parsed is None:
        return base
    if parsed.region_hash in {entry.region, entry.before}:
        return None
    current = {item.name: item for item in record.fields}
    found = tuple(TextChange(name, current[name].text, text.strip()) for name, text in parsed.fields.items()
                  if name in current and current[name].editable and text.strip() != current[name].text)
    edit = replace(base, sha256=parsed.region_hash, changes=found)
    if not found:
        return replace(edit, status="NO_TEXT_CHANGE")
    if any(not item.after for item in found):
        return replace(edit, status="INVALID", reason="TEXT_REMOVED")
    if entry.text != record.text_hash:
        return replace(edit, status="CONFLICT", reason="CHANGED_IN_PADOS")
    in_force = record.kind == "memory" and record.state in changes.IN_FORCE
    return replace(edit, status="READY", memory_id=record.key.partition(":")[2] if in_force else None)


def _inbox_note(path: str, content: str | None) -> Edit:
    """``type``, ``title`` and, for a decision, ``reason`` stand in the front matter; the rest is the text."""
    base = Edit(path, "", path.rpartition("/")[2].removesuffix(".md"), "NONE", "UNREADABLE")
    if content is None:
        return base
    text = normalized(content)
    base = replace(base, sha256=digest(text))
    head, body = "", text
    if text.startswith("---\n") and "\n---\n" in text[3:]:
        head, body = text[4:].split("\n---\n", 1) if not text.startswith("---\n---\n") else ("", text[8:])
    values = {found.group(1): found.group(2).strip().strip("\"'") for found in map(_HEAD.fullmatch, head.split("\n")) if found}
    target = _INBOX.get(values.get("type", ""))
    title = values.get("title") or base.title
    if target is None:
        return replace(base, status="INVALID", reason="TYPE_MISSING")
    texts = [TextChange("text", "", body.strip())]
    if target == "PROPOSED_DECISION":
        texts.append(TextChange("reason", "", values.get("reason", "")))
    if any(not item.after for item in texts):
        return replace(base, title=title, target=target, status="INVALID", reason="TEXT_MISSING")
    return replace(base, title=title, target=target, status="READY", changes=tuple(texts))


def _inbox(root: Path, project_folder: str) -> list[Edit]:
    relative = f"{paths.ROOT}/{project_folder}/{paths.INBOX}"
    base = paths.inside(root, relative)
    if not base.is_dir():
        return []
    names = sorted(item.name for item in base.iterdir() if item.name.endswith(".md") and not paths.is_link(item))
    return [_inbox_note(f"{relative}/{name}", folder.read_note(base / name)) for name in names[:INBOX_MAX]]


def _checked(edit: Edit) -> Edit:
    """The limits and the credential check of the page that will hold the proposal, already in the preview."""
    if edit.status != "READY":
        return edit
    limit = _BODY_MAX if edit.target == "WORK_REQUEST" else 3000 if edit.target == "PROPOSED_DECISION" else _TEXT_MAX
    try:
        clean_text(edit.title, limit=300, code="TITLE_INVALID", required=True)
        for item in edit.changes:
            clean_text(item.after, limit=300 if item.name == "title" else limit, code="TEXT_INVALID", required=True,
                       lines=item.name != "title")
        if edit.target == "WORK_REQUEST":
            clean_text(_request_body(edit), limit=_BODY_MAX + 1000, code="TEXT_INVALID", lines=True)
    except ProductControlError as exc:
        return replace(edit, status="INVALID", reason=exc.code)
    return edit


def _imported(session: Session, project_id: str, edits: Sequence[Edit]) -> list[Edit]:
    keys = {operation_key(project_id, item): item for item in edits if item.sha256}
    values = {"p": project_id, "keys": list(keys)}
    found = {str(row["key"]) for row in rows(session, """
        SELECT operation_key AS key FROM memory_authority_events
        WHERE project_id = CAST(:p AS uuid) AND operation_key = ANY(:keys) UNION ALL
        SELECT idempotency_key FROM control_work_requests
        WHERE project_id = CAST(:p AS uuid) AND idempotency_key = ANY(:keys) UNION ALL
        SELECT evidence_uri FROM memory_decisions
        WHERE project_id = CAST(:p AS uuid) AND evidence_uri = ANY(:keys)""", values)}
    return [replace(item, status="IMPORTED", reason="") if item.sha256 and operation_key(project_id, item) in found
            else item for item in edits]


def preview(session: Session, root: Path, snapshot: Snapshot) -> list[Edit]:
    listing = folder.read_listing(root, snapshot.project_id, snapshot.folder)
    records = {record.key: record for record in snapshot.records}
    edits = []
    for key, entry in listing.entries.items():
        target = paths.inside(root, entry.path)
        if key in records and target.exists():
            edits.append(_edited(records[key], entry, folder.read_note(target)))
    found = [_checked(item) for item in (*edits, *_inbox(root, listing.folder)) if item is not None]
    return sorted(_imported(session, snapshot.project_id, found), key=lambda item: item.path)


def taken(edits: Sequence[Edit]) -> dict[str, str]:
    """Edited notes whose edit already is a proposal: the next export may bring them up to date."""
    return {item.key: item.sha256 for item in edits if item.key and item.status == "IMPORTED"}


def _request_body(edit: Edit) -> str:
    if not edit.key:
        return edit.texts["text"]
    kind, _, identity = edit.key.partition(":")
    parts = [f"Proposed in Obsidian: change the text of this {kind} ({identity})."]
    parts += [f"{item.name}, now:\n{item.before or '-'}\n\n{item.name}, wanted:\n{item.after}" for item in edit.changes]
    return "\n\n".join(parts)


def _propose(session: Session, snapshot: Snapshot, edit: Edit, actor: str) -> str:
    project, key = snapshot.project_id, operation_key(snapshot.project_id, edit)
    record = next((item for item in snapshot.records if item.key == edit.key), None)
    now = {item.name: item.text for item in record.fields} if record else {}
    texts = {**now, **edit.texts}
    if edit.target == "MEMORY_CANDIDATE":
        return changes.propose_text(
            session, project, title=texts.get("title") or edit.title, body=texts["text"], kind="semantic",
            replaces=edit.memory_id, operation_key=key, source_type="obsidian_note",
            source_uri=f"obsidian:{key.rpartition(':')[2]}", actor=actor)
    if edit.target == "PROPOSED_DECISION":
        return changes.propose_decision(session, project, changes.DecisionProposal(
            question=edit.title, decision=texts.get("decision") or texts["text"], reason=texts["reason"]), evidence=key)
    title = f"Obsidian: {edit.title}" if edit.key else edit.title
    made = control_service.create_work_request(session, {
        "project_id": project, "title": title[:300], "body": _request_body(edit), "idempotency_key": key})
    return str(made["id"])


def apply(session: Session, root: Path, snapshot: Snapshot, chosen: Sequence[Chosen], *, actor: str) -> list[dict[str, Any]]:
    """All of the chosen edits or none. Each must still be what the person saw in the preview."""
    found = {item.path: item for item in preview(session, root, snapshot)}
    made = []
    for wanted in {item.path: item for item in chosen}.values():
        edit = found.get(wanted.path)
        if edit is None or edit.sha256 != wanted.sha256:
            raise ProductControlError("VAULT_EDIT_CHANGED", 409)
        if edit.status == "IMPORTED":
            made.append({"path": edit.path, "target": edit.target, "id": None, "status": "IMPORTED"})
            continue
        if edit.status != "READY":
            raise ProductControlError("VAULT_EDIT_NOT_READY", 409)
        made.append({"path": edit.path, "target": edit.target, "id": _propose(session, snapshot, edit, actor),
                     "status": "PROPOSED"})
    return made


def as_json(edit: Edit) -> dict[str, Any]:
    texts: list[Mapping[str, str]] = [{"name": item.name, "before": item.before, "after": item.after} for item in edit.changes]
    return {"path": edit.path, "sha256": edit.sha256, "title": edit.title, "target": edit.target, "status": edit.status,
            "reason": edit.reason, "changes": texts, "replaces": edit.memory_id}
