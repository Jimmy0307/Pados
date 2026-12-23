# SPDX-License-Identifier: AGPL-3.0-only
"""``GET /control/extensions``: what is allowed, reviewed and turned on. It reads four files and contacts nothing.

A browser gets names, states and digests: no token digest, no folder, no argument of a program, and none of the words a
server says about its tools. Every change is a command for the terminal, because each one gives a program access or
narrows it for a program PADOS starts; the approval of a single call is an ordinary approval of the Control Center.
"""
# No postponed annotations here: FastAPI has to see the dependency object of the route.
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import FastAPI

from pados.config import Settings
from pados.extensions.store import ExtensionError
from pados.external_runtimes.cli import runtime_views
from pados.external_runtimes.config import RuntimeStore
from pados.mcp_gateway.model import McpServerEntry
from pados.mcp_gateway.registry import ServerStore
from pados.mcp_gateway.step import StepStore
from pados.mcp_server.clients import ClientStore, McpClient
from pados.skills.cli import skill_view
from pados.skills.store import SkillStore

RECENT_STEPS = 20


def _client(item: McpClient) -> dict[str, Any]:
    return {"name": item.name, "state": item.state(datetime.now(UTC)), "scopes": list(item.scopes),
            "project_ids": list(item.project_ids), "max_classification": item.max_classification.value,
            "expires_at": item.expires_at.isoformat()}


def _server(item: McpServerEntry) -> dict[str, Any]:
    where = urlsplit(item.url).netloc if item.url else Path(item.command[0]).name
    return {"server_id": item.server_id, "transport": "http" if item.url else "stdio", "where": where,
            "state": "ENABLED" if item.enabled else "DISABLED", "project_ids": list(item.project_ids),
            "max_classification": item.max_classification.value,
            "discovered_at": item.discovered_at.isoformat() if item.discovered_at else None,
            "tools": [{"name": tool.name, "state": tool.state, "validated": tool.validated_digest == tool.digest}
                      for tool in item.tools]}


def _steps(directory: Path) -> list[dict[str, Any]]:
    return [{"step_id": item.step.step_id, "server_id": item.step.server_id, "tool": item.step.tool,
             "project_id": item.step.project_id, "status": item.status, "code": item.code,
             "approval_id": item.approval_id} for item in reversed(StepStore(directory).list()[-RECENT_STEPS:])]


def _part(read: Callable[[], list[dict[str, Any]]]) -> dict[str, Any]:
    """A damaged file closes its own part of the page only."""
    try:
        return {"code": None, "items": read()}
    except ExtensionError as exc:
        return {"code": exc.code, "items": []}


def extensions_view(settings: Settings) -> dict[str, Any]:
    directory = Path(settings.extensions_dir).resolve()

    def runtimes() -> list[dict[str, Any]]:
        return [{key: value for key, value in item.items() if key != "where"}
                for item in runtime_views(RuntimeStore(directory).load())]

    return {"clients": _part(lambda: [_client(item) for item in ClientStore(directory).list()]),
            "servers": _part(lambda: [_server(item) for item in ServerStore(directory).list()]),
            "steps": _part(lambda: _steps(directory)),
            "skills": _part(lambda: [skill_view(item) for item in SkillStore(directory).list()]),
            "runtimes": _part(runtimes)}


def register_extension_routes(app: FastAPI, settings: Settings, *, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get("/control/extensions")
    def control_extensions(_: ControlAuth) -> dict[str, Any]:
        return {"status": "ok", **extensions_view(settings)}
