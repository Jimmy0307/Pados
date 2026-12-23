# SPDX-License-Identifier: AGPL-3.0-only
"""The MCP clients the owner allowed: a name, a token, the projects, the scopes and the highest level it may read.

Only the terminal writes this file. It holds the SHA-256 of a token, never the token: the token has 256 random bits, so
a plain digest cannot be guessed back. A client is looked up again for every call, so a revocation counts at once.

A program that asks through MCP hands what it reads to its own model, usually in a cloud. So a client reads PUBLIC
projects only, unless the owner names a higher level, and RESTRICTED never leaves.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, get_args
from uuid import UUID

from pydantic import Field, ValidationError, field_validator, model_validator

from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError, OwnerFile, Record, closed_code

Scope = Literal["projects:read", "knowledge:read", "decisions:read", "drafts:write"]
SCOPES: tuple[Scope, ...] = get_args(Scope)
READ_SCOPES: tuple[Scope, ...] = ("projects:read", "knowledge:read", "decisions:read")
CLIENTS_MAX = 32
DAYS_DEFAULT = 90
DAYS_MAX = 366
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_TOKEN = re.compile(r"^pmcp_([0-9a-f]{16})_[A-Za-z0-9_-]{43}$")
_STORE_INVALID = "MCP_CLIENTS_INVALID"


class McpClient(Record):
    client_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    name: str
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    project_ids: tuple[str, ...]
    scopes: tuple[Scope, ...]
    max_classification: DataClassification = DataClassification.PUBLIC
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not _NAME.fullmatch(value):
            raise ValueError("MCP_CLIENT_NAME_INVALID")
        return value

    @field_validator("project_ids")
    @classmethod
    def _projects(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        try:
            found = tuple(dict.fromkeys(str(UUID(item)) for item in value))
        except ValueError:
            raise ValueError("MCP_CLIENT_PROJECT_INVALID") from None
        if not 1 <= len(found) <= 32:
            raise ValueError("MCP_CLIENT_PROJECT_INVALID")
        return found

    @field_validator("scopes")
    @classmethod
    def _scopes(cls, value: tuple[Scope, ...]) -> tuple[Scope, ...]:
        if not value:
            raise ValueError("MCP_CLIENT_SCOPE_INVALID")
        return tuple(item for item in SCOPES if item in value)

    @model_validator(mode="after")
    def _level(self) -> McpClient:
        if self.max_classification is DataClassification.RESTRICTED:
            raise ValueError("MCP_RESTRICTED_NEVER_RELEASED")
        return self

    def state(self, now: datetime) -> str:
        if self.revoked_at is not None:
            return "REVOKED"
        return "EXPIRED" if now >= self.expires_at else "ACTIVE"


class McpClients(Record):
    schema_version: Literal["pados.mcp.clients.v1"] = "pados.mcp.clients.v1"
    clients: tuple[McpClient, ...] = Field(default=(), max_length=CLIENTS_MAX)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ClientStore:
    def __init__(self, directory: Path) -> None:
        self._file = OwnerFile(Path(directory) / "mcp-clients.json", McpClients, invalid=_STORE_INVALID)

    def list(self) -> tuple[McpClient, ...]:
        return self._file.load().clients

    def add(self, name: str, project_ids: tuple[str, ...], *, scopes: tuple[Scope, ...] = READ_SCOPES,
            max_classification: DataClassification = DataClassification.PUBLIC, days: int = DAYS_DEFAULT,
            now: datetime | None = None) -> tuple[McpClient, str]:
        """The new client and its token. The token is returned this once and stored nowhere."""
        if not 1 <= days <= DAYS_MAX:
            raise ExtensionError("MCP_CLIENT_DAYS_INVALID")
        at = now or datetime.now(UTC)
        client_id = secrets.token_hex(8)
        token = f"pmcp_{client_id}_{secrets.token_urlsafe(32)}"
        try:
            client = McpClient(client_id=client_id, name=name, token_sha256=_digest(token), project_ids=project_ids,
                               scopes=scopes, max_classification=max_classification, created_at=at,
                               expires_at=at + timedelta(days=days))
        except ValidationError as exc:
            raise ExtensionError(closed_code(exc, "MCP_CLIENT_INVALID")) from None

        def edit(current: McpClients) -> McpClients:
            if any(item.name == name and item.state(at) == "ACTIVE" for item in current.clients):
                raise ExtensionError("MCP_CLIENT_NAME_IN_USE")
            kept = [item for item in current.clients if item.name != name]
            if len(kept) >= CLIENTS_MAX:
                raise ExtensionError("MCP_CLIENT_LIMIT_REACHED")
            return McpClients(clients=(*kept, client))

        self._file.change(edit)
        return client, token

    def revoke(self, name: str, *, now: datetime | None = None) -> McpClient:
        at = now or datetime.now(UTC)

        def edit(current: McpClients) -> McpClients:
            if not any(item.name == name for item in current.clients):
                raise ExtensionError("MCP_CLIENT_NOT_FOUND")
            return McpClients(clients=tuple(
                item.model_copy(update={"revoked_at": item.revoked_at or at}) if item.name == name else item
                for item in current.clients))

        return next(item for item in self._file.change(edit).clients if item.name == name)

    def authenticate(self, token: str, *, now: datetime | None = None) -> McpClient:
        """The client this token belongs to, as the file says at this moment."""
        shape = _TOKEN.fullmatch(token)
        given = _digest(token)
        found = next((item for item in self.list() if shape is not None and item.client_id == shape.group(1)
                      and hmac.compare_digest(item.token_sha256, given)), None)
        if found is None:
            raise ExtensionError("MCP_CLIENT_NOT_AUTHORISED")
        state = found.state(now or datetime.now(UTC))
        if state != "ACTIVE":
            raise ExtensionError(f"MCP_CLIENT_{state}")
        return found
