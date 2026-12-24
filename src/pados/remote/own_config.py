# SPDX-License-Identifier: AGPL-3.0-only
"""The remote configuration that ``pados remote init`` writes: ``<home>/data/local/remote/remote.json``.

Only this computer by default. Another address must be named by the owner, must be a private one, and needs an https
origin with a host name: without https a browser gives no key and sends the access code readable. The file holds the
hash of the access code only.
"""
from __future__ import annotations

import ipaddress
import json
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from pados.acceptance_keys.service import OWNER
from pados.config import Settings, lane_settings
from pados.control.security import token_hash
from pados.identity.private_folders import make_private_folder
from pados.identity.store import replace_private_bytes
from pados.remote.config import RemoteConfig
from pados.remote.deployment import classify_bind_address

CONFIG_NAME: Final = "remote.json"
MESSAGES: Final[Mapping[str, str]] = {
    "ADDRESS_NOT_PRIVATE": "This address is open to the internet or to every network. Name one private address of this "
                           "computer, for example the one of your VPN.",
    "ADDRESS_INVALID": "Give the address as numbers, for example 100.64.0.10.",
    "HTTPS_ORIGIN_REQUIRED": "Another device can only use a key and send its access code safely over https. Give the https "
                             "address under which it opens the console: --origin https://name.example",
    "ORIGIN_NEEDS_A_NAME": "A key belongs to a host name; no browser accepts a number address. Use http://localhost or "
                           "an https name.",
    "ORIGIN_INVALID": "Give only scheme, name and port, for example https://name.example:8443.",
    "PROJECT_NOT_FOUND": "There is no project with this id.",
    "NO_PROJECT_YET": "Create a project in the Control Center first.",
    "DATABASE_NOT_READABLE": "The database cannot be read. Run `pados doctor`.",
    "REMOTE_CONFIG_INVALID": "The remote configuration cannot be read. Repair it, or remove it and run `pados remote init`.",
}


class RemoteSetupError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Place:
    address: str
    port: int
    origins: tuple[str, ...]
    rp_id: str

    @property
    def console(self) -> str:
        return f"{self.origins[0]}/ui/remote.html"


def remote_directory(settings: Settings) -> Path:
    return Path(settings.identity_store_dir).expanduser().resolve().parent / "remote"


def _checked_origin(origin: str) -> tuple[str, str]:
    try:
        parts = urlsplit(origin)
        host, _port = parts.hostname or "", parts.port
    except ValueError:
        raise RemoteSetupError("ORIGIN_INVALID") from None
    if parts.scheme not in {"http", "https"} or not host or parts.path.strip("/") or parts.query or parts.fragment \
            or parts.username is not None:
        raise RemoteSetupError("ORIGIN_INVALID")
    try:
        ipaddress.ip_address(host)
        raise RemoteSetupError("ORIGIN_NEEDS_A_NAME")
    except ValueError as exc:
        if isinstance(exc, RemoteSetupError):
            raise
    if parts.scheme == "http" and host != "localhost":
        raise RemoteSetupError("HTTPS_ORIGIN_REQUIRED")
    return f"{parts.scheme}://{parts.netloc.lower()}", host


def place_for(address: str, port: int, origin: str | None) -> Place:
    """Where the console listens and under which name it is opened, or the reason why that is not safe."""
    try:
        literal = str(ipaddress.ip_address(address))
    except ValueError:
        raise RemoteSetupError("ADDRESS_INVALID") from None
    category = classify_bind_address(literal)
    if category not in {"LOOPBACK", "PRIVATE_OVERLAY"}:
        raise RemoteSetupError("ADDRESS_NOT_PRIVATE")
    if origin is None:
        if category != "LOOPBACK":
            raise RemoteSetupError("HTTPS_ORIGIN_REQUIRED")
        # Only the port that this listener holds itself; another one may belong to any program when its server is off.
        return Place(literal, port, (f"http://localhost:{port}",), "localhost")
    checked, host = _checked_origin(origin)
    if category != "LOOPBACK" and not checked.startswith("https://"):
        raise RemoteSetupError("HTTPS_ORIGIN_REQUIRED")
    return Place(literal, port, (checked,), host)


def project_ids(settings: Settings) -> tuple[tuple[str, str], ...]:
    engine = create_engine(lane_settings(settings, settings.operational_database_name).database_url,
                           connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT id::text, name FROM projects ORDER BY name, id")).all()
    except SQLAlchemyError:
        raise RemoteSetupError("DATABASE_NOT_READABLE") from None
    finally:
        engine.dispose()
    return tuple((str(row[0]), str(row[1])) for row in rows)


def read_document(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        RemoteConfig.from_mapping(document)
    except (OSError, ValueError, TypeError, KeyError):
        raise RemoteSetupError("REMOTE_CONFIG_INVALID") from None
    return dict(document)


def document_for(directory: Path, before: Mapping[str, Any] | None, place: Place, projects: Sequence[str], *,
                 new_code: bool) -> tuple[dict[str, Any], str | None]:
    """The whole configuration, and the access code when a new one was made. Other actors of the file stay."""
    kept = dict(before or {})
    actors = [dict(row) for row in kept.get("actors", [])]
    owner = next((row for row in actors if row.get("actor_id") == OWNER), None)
    code = secrets.token_urlsafe(24) if owner is None or new_code else None
    changed = {"may_control_jobs": True, **(owner or {}), "actor_id": OWNER, "may_approve": True, "projects": list(projects),
               **({"credential_hash": token_hash(code)} if code else {})}
    document = {"staging_root": str(directory / "staging"), "ledger_path": str(directory / "ledger" / "intents.jsonl"),
                "project_workspaces": {}, **kept, "bind_host": place.address, "port": place.port,
                "presence": {"rp_id": place.rp_id, "origins": list(place.origins)},
                "actors": [*(row for row in actors if row.get("actor_id") != OWNER), changed]}
    RemoteConfig.from_mapping(document)  # what the server would refuse is never written
    return document, code


def write_document(path: Path, document: Mapping[str, Any]) -> None:
    make_private_folder(path.parent, parents=True, exist_ok=True)
    replace_private_bytes(path, (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
