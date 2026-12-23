# SPDX-License-Identifier: AGPL-3.0-only
"""Make and change the remote configuration without a text editor (``pados remote setup | confirm | show``).

Accepting a result needs an actor of its own, an access code and a registered approval device. All three are decided at
the terminal of this computer; a browser session can start a registration but cannot finish it.
"""
from __future__ import annotations

import json
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, lane_settings
from pados.control.security import token_hash
from pados.install.config_edit import write_text
from pados.remote.config import RemoteConfig
from pados.remote.enrolment import EnrolmentError, PendingEnrolments

OWNER = "owner"


@dataclass(frozen=True)
class Project:
    project_id: str
    name: str
    folder: str


def projects_of(settings: Settings) -> tuple[Project, ...]:
    engine = create_engine(lane_settings(settings, settings.operational_database_name).database_url,
                           connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT id::text, name, root_path FROM projects ORDER BY name, id")).all()
    except SQLAlchemyError:
        raise EnrolmentError("DATABASE_NOT_READABLE") from None
    finally:
        engine.dispose()
    return tuple(Project(str(row[0]), str(row[1]), str(row[2] or "")) for row in rows)


def new_document(home: Path, port: int) -> dict[str, Any]:
    """This computer only. WebAuthn accepts the name ``localhost`` and no address, so the console opens under that name."""
    root = home / "data" / "remote"
    return {"bind_host": "127.0.0.1", "staging_root": str(root / "staging"),
            "ledger_path": str(root / "ledger" / "intents.jsonl"), "project_workspaces": {}, "actors": [],
            "presence": {"rp_id": "localhost", "origins": [f"http://localhost:{port}"]}}


def read_document(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        RemoteConfig.from_mapping(document)
    except (OSError, ValueError, TypeError, KeyError):
        raise EnrolmentError("REMOTE_CONFIG_INVALID") from None
    return dict(document)


def write_document(path: Path, document: Mapping[str, Any]) -> None:
    RemoteConfig.from_mapping(dict(document))  # what the server would refuse is never written
    write_text(path, json.dumps(document, indent=2, ensure_ascii=False) + "\n")


def _actor(document: Mapping[str, Any], actor_id: str) -> dict[str, Any] | None:
    return next((dict(row) for row in document["actors"] if row["actor_id"] == actor_id), None)


def _with_actor(document: Mapping[str, Any], actor: Mapping[str, Any]) -> dict[str, Any]:
    others = [row for row in document["actors"] if row["actor_id"] != actor["actor_id"]]
    return {**document, "actors": [*others, dict(actor)]}


def with_owner(document: Mapping[str, Any], projects: Sequence[Project], *, new_code: bool) -> tuple[dict[str, Any], str | None]:
    """The owner may decide on these projects. The access code is made once; its hash is all that is stored."""
    before = _actor(document, OWNER)
    code = secrets.token_urlsafe(24) if before is None or new_code else None
    actor = {"may_control_jobs": True, "presence_credentials": [], **(before or {}), "actor_id": OWNER, "may_approve": True,
             "projects": [item.project_id for item in projects]}
    if code:
        actor["credential_hash"] = token_hash(code)
    folders = {item.project_id: item.folder for item in projects if item.folder}
    others = {row_project for row in document["actors"] if row["actor_id"] != OWNER for row_project in row.get("projects", [])}
    kept = {key: value for key, value in dict(document.get("project_workspaces") or {}).items() if key in others}
    return {**_with_actor(document, actor), "project_workspaces": {**kept, **folders}}, code


def pending_of(document: Mapping[str, Any]) -> PendingEnrolments:
    return PendingEnrolments(RemoteConfig.from_mapping(dict(document)).pending_enrolments_path)


def confirm(path: Path, typed: str) -> dict[str, Any]:
    """Accept the device with this check code for the actor that described it."""
    document = read_document(path)
    row = pending_of(document).take(typed)
    actor = _actor(document, row["actor_id"])
    if actor is None:
        raise EnrolmentError("REMOTE_ACTOR_UNKNOWN")
    known = actor.get("presence_credentials", [])
    if any(item["credential_id"] == row["descriptor"]["credential_id"] for item in known):
        raise EnrolmentError("DEVICE_ALREADY_REGISTERED")
    write_document(path, _with_actor(document, {**actor, "presence_credentials": [*known, row["descriptor"]]}))
    return {"actor_id": row["actor_id"], "label": row["descriptor"]["label"], "devices": len(known) + 1}


def remove_devices(path: Path) -> int:
    document = read_document(path)
    actor = _actor(document, OWNER)
    if actor is None:
        raise EnrolmentError("REMOTE_ACTOR_UNKNOWN")
    write_document(path, _with_actor(document, {**actor, "presence_credentials": []}))
    return len(actor.get("presence_credentials", []))
