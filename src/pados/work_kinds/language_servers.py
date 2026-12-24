# SPDX-License-Identifier: AGPL-3.0-only
"""The language servers the owner allowed on this computer.

Only ``pados language-server allow`` writes this file, for a person at the terminal. That command keeps a copy of the server;
a work request names a server, the version and the SHA-256 of that copy are bound into the request and shown for approval,
and both are compared again at the step. This module runs nothing and knows no server:
the pack of language servers has the closed list and starts one, inside the sandbox.
"""
from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from pados.connectivity.storage import atomic_write_json, store_lock
from pados.work_kinds.project_checks import CheckError

SCHEMA: Final = "pados.language-servers.v1"
MAX_BYTES = 64 * 1024


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AllowedServer(_Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")
    label: str = Field(min_length=1, max_length=80)
    version: str = Field(pattern=r"^[0-9][0-9A-Za-z.+-]{0,59}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")  # of the copy: every path and every content

    def bound(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class ServerNotUsable(Exception):
    """``code`` is closed; ``detail`` names what is missing or where it was looked for."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class KnownName:
    name: str
    install: str  # what a person types to install it
    reads: tuple[str, ...]


@dataclass(frozen=True)
class ServerCopy:
    server: AllowedServer
    place: Path
    package: Path  # what was copied
    node: Path | None


class ServerSource(Protocol):
    """A pack that knows language servers declares one as ``LANGUAGE_SERVER_SOURCE`` beside its kinds of work."""

    def known(self) -> tuple[KnownName, ...]: ...
    def copy(self, name: str, folder: Path | None, copies: Path, projects: tuple[Path, ...]) -> ServerCopy: ...
    def prove(self, server: AllowedServer, place: Path, area: Path) -> None: ...
    def discard(self, copies: Path, name: str, keeping: Path | None = None) -> None: ...


class _File(_Model):
    schema_version: Literal["pados.language-servers.v1"] = Field(default=SCHEMA, alias="schema")
    servers: tuple[AllowedServer, ...] = ()


class LanguageServers:
    """The list, and the folder that holds the copies and the work of the sandbox."""

    def __init__(self, path: str | Path, area: Path) -> None:
        self.path, self.area = Path(path), area

    def allowed(self) -> tuple[AllowedServer, ...]:
        try:
            facts = os.lstat(self.path)
        except FileNotFoundError:
            return ()
        try:
            if not stat.S_ISREG(facts.st_mode) or facts.st_size > MAX_BYTES:
                raise ValueError("LANGUAGE_SERVERS_FILE_INVALID")
            return _File.model_validate(json.loads(self.path.read_bytes())).servers
        except (OSError, ValueError):
            raise CheckError("LANGUAGE_SERVERS_FILE_INVALID") from None

    def folder(self, server: AllowedServer) -> Path:
        return self.area / "copies" / f"{server.name}-{server.sha256[:16]}"

    def bound(self, _project_id: str, name: str) -> dict[str, Any]:
        found = next((item for item in self.allowed() if item.name == name), None)
        if found is None:
            raise CheckError("LANGUAGE_SERVER_NOT_ALLOWED", name)
        return found.bound()

    def for_step(self, _project_id: str, bound: dict[str, Any]) -> dict[str, Any]:
        """The server as approved, with its place on this computer; refused when the owner changed it since."""
        found = next((item for item in self.allowed() if item.bound() == bound), None)
        if found is None:
            raise CheckError("LANGUAGE_SERVER_CHANGED", str(bound.get("label") or ""))
        return {**bound, "folder": str(self.folder(found)), "area": str(self.area)}

    def put(self, server: AllowedServer) -> None:
        self._change(lambda found: tuple(sorted((*(item for item in found if item.name != server.name), server), key=lambda item: item.name)))

    def remove(self, name: str) -> None:
        self.bound("", name)
        self._change(lambda found: tuple(item for item in found if item.name != name))

    def _change(self, change: Callable[[tuple[AllowedServer, ...]], tuple[AllowedServer, ...]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with store_lock(self.path):
            atomic_write_json(self.path, _File(servers=change(self.allowed())).model_dump(mode="json", by_alias=True))


def language_servers(settings: Any) -> LanguageServers:
    from pados.install.home import resolve_home

    return LanguageServers(settings.language_servers_path, resolve_home() / "language-servers")
