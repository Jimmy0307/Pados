# SPDX-License-Identifier: AGPL-3.0-only
"""The registered MCP servers (``mcp-servers.json``). Only the terminal writes it.

Registering starts nothing. Discovery stores what the server says it offers and approves nothing. An approval names the
digest of one tool; a tool whose description or schema changed keeps the old approval on record and is closed until a
person approves the new text. A changed program closes every tool of the server.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pados.enterprise.classification import DataClassification
from pados.enterprise.secrets import looks_like_secret
from pados.enterprise.secrets import redact as without_secrets
from pados.extensions.json_schema import check_schema
from pados.extensions.store import ExtensionError, OwnerFile, closed_code, strings
from pados.mcp_gateway.model import (
    McpServerEntry,
    McpServers,
    PinnedTool,
    ToolApproval,
    digest_of,
    pinned_files,
)
from pados.mcp_gateway.session import tool_digest

MAX_OUTPUT_SCHEMA = 64 * 1024


def _enforceable(schema: Any) -> dict[str, Any] | None:
    try:
        check_schema(schema)
    except ExtensionError:
        return None
    return None if any(looks_like_secret(item) for item in strings(schema)) else dict(schema)


def pinned_tool(tool: Mapping[str, Any]) -> PinnedTool:
    """The stored form. The digest is over the original text, also where the stored text is shortened."""
    description, title = tool.get("description"), tool.get("title")
    return PinnedTool(name=str(tool["name"])[:128], title=without_secrets(title)[:200] if isinstance(title, str) else "",
                      description=without_secrets(description)[:8000] if isinstance(description, str) else "",
                      input_schema=_enforceable(tool.get("inputSchema")) if len(str(tool["name"])) <= 128 else None,
                      output_schema=_enforceable(tool.get("outputSchema")), digest=tool_digest(tool))


class ServerStore:
    def __init__(self, directory: Path) -> None:
        self._file = OwnerFile(Path(directory) / "mcp-servers.json", McpServers, invalid="MCP_SERVERS_INVALID")

    def list(self) -> tuple[McpServerEntry, ...]:
        return self._file.load().servers

    def get(self, server_id: str) -> McpServerEntry:
        found = next((item for item in self.list() if item.server_id == server_id), None)
        if found is None:
            raise ExtensionError("MCP_SERVER_NOT_FOUND")
        return found

    def add(self, server_id: str, *, project_ids: tuple[str, ...], command: tuple[str, ...] = (),
            url: str | None = None, env_names: tuple[str, ...] = (), auth_env: str | None = None,
            max_classification: DataClassification = DataClassification.PUBLIC) -> McpServerEntry:
        try:
            entry = McpServerEntry(server_id=server_id, command=command, url=url, env_names=env_names, auth_env=auth_env,
                                   project_ids=project_ids, max_classification=max_classification,
                                   registered_at=datetime.now(UTC))
        except ValidationError as exc:
            raise ExtensionError(closed_code(exc, "MCP_SERVER_INVALID")) from None
        entry = entry.model_copy(update={"files": pinned_files(command)})
        if command and command[0] not in {item.path for item in entry.files}:
            raise ExtensionError("MCP_SERVER_PROGRAM_UNREADABLE")

        def edit(current: McpServers) -> McpServers:
            if any(item.server_id == server_id for item in current.servers):
                raise ExtensionError("MCP_SERVER_ID_IN_USE")
            if len(current.servers) >= 16:
                raise ExtensionError("MCP_SERVER_LIMIT_REACHED")
            return McpServers(servers=(*current.servers, entry))

        self._file.change(edit)
        return entry

    def _edit(self, server_id: str, change: Callable[[McpServerEntry], McpServerEntry | None]) -> McpServerEntry | None:
        result: list[McpServerEntry | None] = []

        def edit(current: McpServers) -> McpServers:
            kept: list[McpServerEntry] = []
            for item in current.servers:
                if item.server_id != server_id:
                    kept.append(item)
                    continue
                changed = change(item)
                result.append(changed)
                if changed is not None:
                    kept.append(changed)
            if not result:
                raise ExtensionError("MCP_SERVER_NOT_FOUND")
            return McpServers(servers=tuple(kept))

        self._file.change(edit)
        return result[0]

    def remove(self, server_id: str) -> None:
        self._edit(server_id, lambda _: None)

    def set_enabled(self, server_id: str, enabled: bool) -> None:
        self._edit(server_id, lambda item: item.model_copy(update={"enabled": enabled}))

    def discovered(self, before: McpServerEntry, files: tuple[Any, ...], reported: Mapping[str, str],
                   tools: Sequence[Mapping[str, Any]]) -> McpServerEntry:
        """Store what a discovery of ``before`` found. An approval survives only on the same program."""
        same_program = files == before.files

        def change(item: McpServerEntry) -> McpServerEntry:
            if item != before:
                raise ExtensionError("MCP_SERVER_CHANGED_MEANWHILE")
            old = {tool.name: tool for tool in item.tools} if same_program else {}
            found = tuple(tool if (known := old.get(tool.name)) is None else tool.model_copy(update={
                "approval": known.approval, "validated_digest": known.validated_digest})
                for tool in map(pinned_tool, tools))
            return item.model_copy(update={"files": files, "reported": dict(reported), "tools": found,
                                           "discovered_at": datetime.now(UTC)})

        changed = self._edit(before.server_id, change)
        if changed is None:  # pragma: no cover - ``change`` always returns an entry
            raise ExtensionError("MCP_SERVER_NOT_FOUND")
        return changed

    def _tool(self, server_id: str, name: str, change: Callable[[PinnedTool], PinnedTool]) -> None:
        def edit(item: McpServerEntry) -> McpServerEntry:
            if item.tool(name) is None:
                raise ExtensionError("MCP_TOOL_NOT_FOUND")
            return item.model_copy(update={"tools": tuple(change(tool) if tool.name == name else tool
                                                          for tool in item.tools)})

        self._edit(server_id, edit)

    def approve_tool(self, server_id: str, name: str, digest: str) -> None:
        """Approve exactly the text with this digest; the caller got it from what the person was shown."""
        def change(tool: PinnedTool) -> PinnedTool:
            if tool.digest != digest:
                raise ExtensionError("MCP_TOOL_CHANGED")
            if tool.input_schema is None:
                raise ExtensionError("MCP_TOOL_SCHEMA_UNSUPPORTED")
            return tool.model_copy(update={"approval": ToolApproval(digest=digest, approved_at=datetime.now(UTC))})

        self._tool(server_id, name, change)

    def withdraw_tool(self, server_id: str, name: str) -> None:
        self._tool(server_id, name, lambda tool: tool.model_copy(update={"approval": None}))

    def validated(self, server_id: str, name: str, digest: str) -> None:
        self._tool(server_id, name, lambda tool: tool if tool.digest != digest else tool.model_copy(
            update={"validated_digest": digest}))


def usable(entry: McpServerEntry, name: str) -> PinnedTool:
    """The approved tool, or the reason why it is closed. Reads the program files again."""
    if not entry.enabled:
        raise ExtensionError("MCP_SERVER_DISABLED")
    tool = entry.tool(name)
    if tool is None:
        raise ExtensionError("MCP_TOOL_NOT_FOUND")
    if tool.state != "AUTHORISED":
        raise ExtensionError({"UNSUPPORTED": "MCP_TOOL_SCHEMA_UNSUPPORTED", "CHANGED": "MCP_TOOL_CHANGED"}
                             .get(tool.state, "MCP_TOOL_NOT_APPROVED"))
    if any(digest_of(item.path) != item.sha256 for item in entry.files):
        raise ExtensionError("MCP_SERVER_PROGRAM_CHANGED")
    return tool


def schema_text(tool: PinnedTool) -> str:
    return json.dumps(tool.input_schema, indent=2, sort_keys=True, ensure_ascii=True)
