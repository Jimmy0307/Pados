# SPDX-License-Identifier: AGPL-3.0-only
"""What PADOS knows about a registered MCP server and its tools."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from pados.connectivity.egress import endpoint_is_loopback
from pados.enterprise.classification import DataClassification
from pados.enterprise.secrets import reserved_env_name
from pados.execution.context import canonical_hash
from pados.extensions.store import ExtensionError, Record

SERVER_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_NOT_A_SERVER = frozenset({"npx", "uvx", "pipx", "bunx", "pnpx", "npm", "pnpm", "yarn", "uv", "pip", "cmd", "powershell",
                           "pwsh", "sh", "bash", "dash", "zsh", "fish", "wsl", "sudo", "env", "docker"})
_SCRIPTS = frozenset({".bat", ".cmd", ".ps1", ".sh"})
# \\host\share, //host/share, \\?\UNC\..., also after "=", ";" or a short option, and file://host/...
_NETWORK_PLACE = re.compile(r"(?:^(?:-[A-Za-z])?|[^\w:.\\/])[\\/]{2}|file:(?:[\\/]{2}[^\\/]|[\\/]{4})", re.IGNORECASE)
MAX_PINNED_FILE = 1024 * 1024 * 1024


class PinnedFile(Record):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _local_file(value: str) -> bool:
    path = Path(value)
    return path.is_absolute() and not value.startswith(("\\\\", "//")) and path.is_file()


def digest_of(path: str) -> str:
    try:
        with open(path, "rb") as handle:
            if handle.seek(0, 2) > MAX_PINNED_FILE:
                raise ExtensionError("MCP_SERVER_PROGRAM_UNREADABLE")
            handle.seek(0)
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        raise ExtensionError("MCP_SERVER_PROGRAM_UNREADABLE") from None


def pinned_files(command: tuple[str, ...]) -> tuple[PinnedFile, ...]:
    """The program and every argument that names a file, also as ``--name=file``: together they are what will run."""
    named = (part for item in command for part in _parts(item))
    return tuple(PinnedFile(path=item, sha256=digest_of(item)) for item in dict.fromkeys(named) if _local_file(item))


def _parts(argument: str) -> tuple[str, ...]:
    """The argument, and what follows each "=" in it."""
    return argument, *(argument[at + 1:] for at, character in enumerate(argument) if character == "=")


class ToolApproval(Record):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    approved_at: datetime


class PinnedTool(Record):
    """One tool as the server described it at the last discovery. All of its text comes from a stranger."""

    name: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=8000)
    input_schema: dict[str, Any] | None  # None: PADOS cannot enforce it, so the tool cannot be approved
    output_schema: dict[str, Any] | None = None
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    approval: ToolApproval | None = None
    validated_digest: str | None = None  # an approved call with this digest ended with a well-formed result

    @property
    def state(self) -> str:
        if self.input_schema is None:
            return "UNSUPPORTED"
        if self.approval is None:
            return "DISCOVERED"
        return "AUTHORISED" if self.approval.digest == self.digest else "CHANGED"


class McpServerEntry(Record):
    server_id: str
    command: tuple[str, ...] = Field(default=(), max_length=40)
    url: str | None = Field(default=None, max_length=400)
    env_names: tuple[str, ...] = Field(default=(), max_length=16)  # passed on by name; a value is never stored
    auth_env: str | None = None  # the variable that holds a bearer token for ``url``
    project_ids: tuple[str, ...] = Field(min_length=1, max_length=32)
    max_classification: DataClassification = DataClassification.PUBLIC
    enabled: bool = True
    files: tuple[PinnedFile, ...] = ()
    registered_at: datetime
    discovered_at: datetime | None = None
    reported: dict[str, str] = Field(default_factory=dict)  # name, version and protocol the server states
    tools: tuple[PinnedTool, ...] = Field(default=(), max_length=200)

    @field_validator("server_id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not SERVER_ID.fullmatch(value):
            raise ValueError("MCP_SERVER_ID_INVALID")
        return value

    @field_validator("project_ids")
    @classmethod
    def _projects(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return project_uuids(value)

    @field_validator("env_names")
    @classmethod
    def _env(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for name in value:
            check_environment_name(name)
        return tuple(dict.fromkeys(value))

    @model_validator(mode="after")
    def _one_transport(self) -> McpServerEntry:
        if bool(self.command) == (self.url is not None):
            raise ValueError("MCP_SERVER_NEEDS_A_COMMAND_OR_A_URL")
        if self.max_classification is DataClassification.RESTRICTED:
            raise ValueError("MCP_RESTRICTED_NEVER_RELEASED")
        if self.url is not None:
            check_url(self.url)
            if self.env_names:
                raise ValueError("MCP_SERVER_ENV_ONLY_FOR_A_COMMAND")
        else:
            check_command(self.command)
        if self.auth_env is not None:
            check_environment_name(self.auth_env)
            if self.url is None:
                raise ValueError("MCP_SERVER_AUTH_ONLY_FOR_A_URL")
        return self

    @property
    def digest(self) -> str:
        """What a step's approval names: where the call goes, with which program, for which projects and level."""
        return canonical_hash({"command": list(self.command), "url": self.url, "env": list(self.env_names),
                               "auth": self.auth_env, "files": [[item.path, item.sha256] for item in self.files],
                               "projects": sorted(self.project_ids), "level": self.max_classification.value})

    def tool(self, name: str) -> PinnedTool | None:
        return next((item for item in self.tools if item.name == name), None)


def project_uuids(value: tuple[str, ...]) -> tuple[str, ...]:
    try:
        return tuple(dict.fromkeys(str(UUID(item)) for item in value))
    except ValueError:
        raise ValueError("MCP_SERVER_PROJECT_INVALID") from None


def check_environment_name(name: str) -> None:
    if not _ENV_NAME.fullmatch(name):
        raise ValueError("MCP_SERVER_ENV_NAME_INVALID")
    if reserved_env_name(name) or name.upper().startswith("PADOS_"):
        raise ValueError("MCP_SERVER_ENV_RESERVED")


def check_command(command: tuple[str, ...]) -> None:
    if any(not item or "\x00" in item or len(item) > 1000 for item in command):
        raise ValueError("MCP_SERVER_COMMAND_INVALID")
    program = Path(command[0])
    if not program.is_absolute() or command[0].startswith(("\\\\", "//")):
        raise ValueError("MCP_SERVER_COMMAND_MUST_BE_ABSOLUTE")
    if any(_NETWORK_PLACE.search(item) for item in command[1:]):  # another computer could exchange that file at any time
        raise ValueError("MCP_SERVER_COMMAND_NETWORK_PATH")
    if program.stem.lower() in _NOT_A_SERVER or program.suffix.lower() in _SCRIPTS:
        # A shell gives arguments a second meaning, and a package runner downloads what it then runs.
        raise ValueError("MCP_SERVER_COMMAND_IS_A_SHELL_OR_INSTALLER")


def check_url(url: str) -> None:
    parts = urlsplit(url)
    try:
        _ = parts.port
    except ValueError:
        raise ValueError("MCP_SERVER_URL_INVALID") from None
    if not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment or parts.query:
        raise ValueError("MCP_SERVER_URL_INVALID")
    if parts.scheme != "https" and not (parts.scheme == "http" and endpoint_is_loopback(url)):
        raise ValueError("MCP_SERVER_URL_NEEDS_HTTPS_OR_LOOPBACK")


class McpServers(Record):
    schema_version: Literal["pados.mcp.servers.v1"] = "pados.mcp.servers.v1"
    servers: tuple[McpServerEntry, ...] = Field(default=(), max_length=16)
