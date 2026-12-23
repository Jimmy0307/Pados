# SPDX-License-Identifier: AGPL-3.0-only
"""The Model Context Protocol, server side, over newline-delimited JSON-RPC 2.0. Tools only.

A small implementation of its own: the official Python SDK brings an HTTP server, an authentication library and native
Windows packages into the runtime, and PADOS needs four methods. ``tests/mcp_server`` checks every kind of message
against the published schema of each version named here.

Nothing here knows PADOS: who may ask, and what an answer may contain, is decided by the ``ToolHost``.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18")  # newest first
MAX_REQUEST_BYTES = 256 * 1024
MAX_RESULT_BYTES = 96 * 1024
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
NOT_AUTHORISED = -32001  # in the range JSON-RPC leaves to an implementation


class RpcError(Exception):
    def __init__(self, number: int, message: str) -> None:
        super().__init__(message)
        self.number = number
        self.message = message


@dataclass(frozen=True)
class ToolAnswer:
    """What a tool gives back: a JSON object, or a refusal that the calling model can read and correct."""

    document: Mapping[str, Any]
    refused: bool = False


class ToolHost(Protocol):
    def admit(self) -> None:
        """Raise ``RpcError`` unless this client may talk to PADOS now."""

    def tools(self) -> list[dict[str, Any]]: ...

    def call(self, name: str, arguments: Mapping[str, Any]) -> ToolAnswer: ...


def encode(message: Mapping[str, Any]) -> bytes:
    """One line. ``ensure_ascii`` also keeps line separators of a document out of the framing."""
    return json.dumps(message, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def _error(request_id: Any, number: int, message: str) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "error": {"code": number, "message": message}}
    return {**body, "id": request_id} if request_id is not None else body


def _constant(_: str) -> Any:
    raise ValueError("NOT_JSON")


class McpServer:
    """One connection. ``handle`` takes one line and gives the reply, or nothing for a notification."""

    def __init__(self, host: ToolHost, *, name: str, version: str, instructions: str) -> None:
        self._host = host
        self._info = {"name": name, "version": version}
        self._instructions = instructions
        self._started = False

    def handle(self, line: bytes) -> bytes | None:
        try:
            message = json.loads(line.decode("utf-8"), parse_constant=_constant)
        except (ValueError, RecursionError):
            return encode(_error(None, PARSE_ERROR, "Parse error"))
        reply = self._reply(message)
        return None if reply is None else encode(reply)

    def too_large(self) -> bytes:
        return encode(_error(None, INVALID_REQUEST, "Request too large"))

    def _reply(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "Invalid Request")
        if "method" not in message and ("result" in message or "error" in message):
            return None  # an answer to a request this server never sends
        request_id, method, params = message.get("id"), message.get("method"), message.get("params", {})
        valid_id = isinstance(request_id, str | int) and not isinstance(request_id, bool)
        if not isinstance(method, str) or ("id" in message and not valid_id):
            return _error(request_id if valid_id else None, INVALID_REQUEST, "Invalid Request")
        if "id" not in message:
            return None  # a notification is never answered; none of them changes anything here
        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "Invalid params")
            return {"jsonrpc": "2.0", "id": request_id, "result": self._dispatch(method, params)}
        except RpcError as exc:
            return _error(request_id, exc.number, exc.message)
        except Exception:  # noqa: BLE001 - one failed call must not end the connection or leak a message
            return _error(request_id, INTERNAL_ERROR, "Internal error")

    def _dispatch(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if method == "ping":
            return {}
        if method == "initialize":
            return self._initialize(params)
        if not self._started:
            raise RpcError(INVALID_REQUEST, "Not initialized")
        if method == "tools/list":
            self._host.admit()
            return {"tools": self._host.tools()}
        if method == "tools/call":
            return self._call(params)
        raise RpcError(METHOD_NOT_FOUND, "Method not found")

    def _initialize(self, params: Mapping[str, Any]) -> dict[str, Any]:
        asked = params.get("protocolVersion")
        if not isinstance(asked, str):
            raise RpcError(INVALID_PARAMS, "Invalid params")
        self._host.admit()
        self._started = True
        return {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {}}, "serverInfo": self._info, "instructions": self._instructions}

    def _call(self, params: Mapping[str, Any]) -> dict[str, Any]:
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "Invalid params")
        answer = self._host.call(name, arguments)
        text = json.dumps(answer.document, ensure_ascii=False, sort_keys=True, default=str)
        return {"content": [{"type": "text", "text": text}], "structuredContent": json.loads(text),
                "isError": answer.refused}
