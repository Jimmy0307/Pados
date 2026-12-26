# SPDX-License-Identifier: AGPL-3.0-only
"""Discovery and the one call of a tool, over whichever transport the server is registered with."""
from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from pados.extensions.store import ExtensionError
from pados.mcp_gateway.containment import converse_contained
from pados.mcp_gateway.http_client import converse_http
from pados.mcp_gateway.model import McpServerEntry, PinnedTool, pinned_files
from pados.mcp_gateway.registry import ServerStore
from pados.mcp_gateway.session import Allowed

DISCOVER_SECONDS = 60.0
_MASK = "[REDACTED]"


def _masked(value: Any, secrets: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, _MASK)
        return value
    if isinstance(value, dict):
        return {_masked(key, secrets): _masked(item, secrets) for key, item in value.items()}
    return [_masked(item, secrets) for item in value] if isinstance(value, list) else value


def _converse(entry: McpServerEntry, work: Mapping[str, Any], timeout_seconds: float,
              allowed: Allowed | None = None) -> dict[str, Any]:
    """A server that sends back a value it was given does not get it stored or shown."""
    run = converse_http if entry.url is not None else converse_contained
    names = (*entry.env_names, *((entry.auth_env,) if entry.auth_env else ()))
    secrets = tuple(value for name in names if len(value := os.environ.get(name, "")) >= 6)
    found = _masked(run(entry, work, timeout_seconds, allowed), secrets)
    if not isinstance(found, dict):  # pragma: no cover - masking keeps the shape
        raise ExtensionError("MCP_WORKER_FAILED")
    return found


def discover(store: ServerStore, server_id: str, *, timeout_seconds: float = DISCOVER_SECONDS) -> McpServerEntry:
    """Ask a registered server what it offers and store that. Nothing becomes usable by this."""
    entry = store.get(server_id)
    if not entry.enabled:
        raise ExtensionError("MCP_SERVER_DISABLED")
    files = pinned_files(entry.command)
    found = _converse(entry, {"operation": "DISCOVER"}, timeout_seconds)
    return store.discovered(entry, files, found["server"], found["tools"])


def call_tool(entry: McpServerEntry, tool: PinnedTool, arguments: Mapping[str, Any],
              timeout_seconds: float, *, allowed: Allowed | None = None) -> dict[str, Any]:
    """The result of an approved call. The server is asked for the tool again first and must describe it as approved. Then
    ``allowed`` is asked, and only then the arguments leave."""
    work = {"operation": "CALL", "tool": tool.name, "tool_digest": tool.digest, "arguments": dict(arguments)}
    found: dict[str, Any] = _converse(entry, work, timeout_seconds, allowed)["result"]
    return found


