# SPDX-License-Identifier: AGPL-3.0-only
"""One conversation with an MCP server: what it offers, and one call of a pinned tool. Standard library only, because
the contained worker loads it as well.

The server is a stranger. Its answers are bounded, reduced to the fields PADOS knows, and never interpreted.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from pados.capability_loop.mcp_stdio import McpError

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
CLIENT_INFO = {"name": "pados", "version": "1"}
MAX_TOOLS = 200
MAX_PAGES = 20
MAX_RESULT_BYTES = 256 * 1024
_TOOL_FIELDS = ("name", "title", "description", "inputSchema", "outputSchema", "annotations")

Ask = Callable[[str, Mapping[str, Any], float], dict[str, Any]]
Allowed = Callable[[], None]  # raises when the call may not happen any more


class Clock:
    """One deadline for the whole conversation."""

    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def left(self) -> float:
        remaining = self._end - time.monotonic()
        if remaining <= 0:
            raise McpError("MCP_TIMEOUT")
        return remaining


def tool_digest(tool: Mapping[str, Any]) -> str:
    """SHA-256 over everything a person reads before approving, and everything PADOS checks arguments against."""
    seen = {key: tool[key] for key in _TOOL_FIELDS if key in tool}
    return hashlib.sha256(json.dumps(seen, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
                          .encode("ascii")).hexdigest()


def server_facts(result: Mapping[str, Any]) -> dict[str, str]:
    """Name and version as the server states them, after checking that both sides speak one protocol."""
    version = result.get("protocolVersion")
    if version not in SUPPORTED_VERSIONS:
        raise McpError("MCP_PROTOCOL_VERSION_UNSUPPORTED")
    info = result.get("serverInfo")
    found = info if isinstance(info, Mapping) else {}
    return {"protocol": str(version), "name": str(found.get("name", ""))[:80], "version": str(found.get("version", ""))[:40]}


def list_tools(ask: Ask, clock: Clock) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        page = ask("tools/list", {"cursor": cursor} if cursor else {}, clock.left())
        found = page.get("tools")
        if not isinstance(found, list):
            raise McpError("MCP_MALFORMED")
        for item in found:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise McpError("MCP_MALFORMED")
            tools.append({key: item[key] for key in _TOOL_FIELDS if key in item})
        if len(tools) > MAX_TOOLS:
            raise McpError("MCP_TOO_MANY_TOOLS")
        cursor = page.get("nextCursor")
        if cursor is None:
            break
        if not isinstance(cursor, str) or len(cursor) > 4096:
            raise McpError("MCP_MALFORMED")
    else:
        raise McpError("MCP_TOO_MANY_TOOLS")
    if len({tool["name"] for tool in tools}) != len(tools):
        raise McpError("MCP_TOOL_NAME_DUPLICATE")  # which of them would be called?
    return tools


def _content(item: Any) -> dict[str, Any]:
    """Text stays; a picture, a sound or a resource is only named by type, size and digest."""
    if not isinstance(item, Mapping) or not isinstance(item.get("type"), str):
        raise McpError("MCP_MALFORMED")
    if item["type"] == "text" and isinstance(item.get("text"), str):
        return {"type": "text", "text": item["text"]}
    data = item.get("data")
    try:
        raw = base64.b64decode(data, validate=True) if isinstance(data, str) else json.dumps(item, sort_keys=True).encode()
    except (binascii.Error, ValueError):
        raise McpError("MCP_MALFORMED") from None
    return {"type": "omitted", "kind": item["type"][:40], "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def tool_result(result: Mapping[str, Any]) -> dict[str, Any]:
    content = result.get("content", [])
    structured = result.get("structuredContent")
    if not isinstance(content, list) or not (structured is None or isinstance(structured, dict)):
        raise McpError("MCP_MALFORMED")
    found = {"content": [_content(item) for item in content], "structured": structured,
             "is_error": result.get("isError") is True}
    if len(json.dumps(found).encode("ascii")) > MAX_RESULT_BYTES:
        raise McpError("MCP_RESULT_TOO_LARGE")
    return found


def converse(ask: Ask, opened: Mapping[str, Any], work: Mapping[str, Any], clock: Clock,
             allowed: Allowed | None = None) -> dict[str, Any]:
    """``work`` names what to do: list the tools, or call one whose digest is still the approved one. ``allowed`` is asked
    last, right before the arguments leave: the server may have taken its time, and a person may have said no meanwhile."""
    facts = server_facts(opened)
    tools = list_tools(ask, clock)
    if work["operation"] == "DISCOVER":
        return {"server": facts, "tools": tools}
    tool = next((item for item in tools if item["name"] == work["tool"]), None)
    if tool is None:
        raise McpError("MCP_TOOL_GONE")
    if tool_digest(tool) != work["tool_digest"]:
        raise McpError("MCP_TOOL_CHANGED")  # asked again right before the call: approval was for the old text
    if allowed is not None:
        allowed()
    answer = ask("tools/call", {"name": work["tool"], "arguments": work["arguments"]}, clock.left())
    return {"server": facts, "result": tool_result(answer)}
