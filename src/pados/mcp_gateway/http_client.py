# SPDX-License-Identifier: AGPL-3.0-only
"""The same conversation with an MCP server over Streamable HTTP.

Only the registered address is ever contacted: no redirect is followed, no proxy or credential is taken from the
environment, and the body is read up to a limit under one deadline. Compression is neither asked for nor accepted: a few
kilobytes can unpack to gigabytes before a limit on the unpacked size is even looked at. The bearer token comes from the environment
variable the owner named and appears in no answer, record or error.
"""
from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

import httpx

from pados.capability_loop.mcp_stdio import McpError
from pados.extensions.store import ExtensionError
from pados.mcp_gateway.containment import named_values
from pados.mcp_gateway.model import McpServerEntry
from pados.mcp_gateway.session import CLIENT_INFO, SUPPORTED_VERSIONS, Allowed, Clock, converse

MAX_BODY_BYTES = 4 * 1024 * 1024
_MAX_SESSION_ID = 512


IDENTITY = {"Accept-Encoding": "identity"}


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False)


class HttpSession:
    def __init__(self, client: httpx.Client, url: str, token: str | None, clock: Clock) -> None:
        self._client = client
        self._url = url
        self._clock = clock
        self._headers = {**IDENTITY, "Accept": "application/json, text/event-stream",
                         "Content-Type": "application/json",
                         **({"Authorization": f"Bearer {token}"} if token else {})}
        self._next = 0

    def open(self) -> dict[str, Any]:
        result = self.ask("initialize", {"protocolVersion": SUPPORTED_VERSIONS[0], "capabilities": {},
                                         "clientInfo": CLIENT_INFO}, self._clock.left())
        if result.get("protocolVersion") in SUPPORTED_VERSIONS:
            self._headers["MCP-Protocol-Version"] = str(result["protocolVersion"])
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, None)
        return result

    def ask(self, method: str, params: Mapping[str, Any], _: float) -> dict[str, Any]:
        self._next += 1
        message = self._post({"jsonrpc": "2.0", "id": self._next, "method": method, "params": dict(params)}, self._next)
        if message is None or "error" in message:
            raise McpError("MCP_RPC_ERROR")
        result = message.get("result")
        if not isinstance(result, dict):
            raise McpError("MCP_MALFORMED")
        return result

    def _post(self, message: Mapping[str, Any], wanted: int | None) -> dict[str, Any] | None:
        try:
            with self._client.stream("POST", self._url, json=message, headers=self._headers,
                                     timeout=self._clock.left()) as response:
                if response.status_code in (401, 403):
                    raise McpError("MCP_HTTP_UNAUTHORISED")
                if not 200 <= response.status_code < 300:  # a redirect ends here as well
                    raise McpError("MCP_HTTP_STATUS")
                if "content-encoding" in response.headers:
                    raise McpError("MCP_HTTP_ENCODING_UNSUPPORTED")
                session = response.headers.get("mcp-session-id")
                if session and len(session) <= _MAX_SESSION_ID and session.isascii() and session.isprintable():
                    self._headers["Mcp-Session-Id"] = session
                if wanted is None:
                    return None
                return self._answer(response, wanted)
        except httpx.TimeoutException:
            raise McpError("MCP_TIMEOUT") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise McpError("MCP_HTTP_UNREACHABLE") from None

    def _lines(self, response: httpx.Response) -> Iterator[bytes]:
        """Lines of the body, read under the size limit and the deadline."""
        size, rest = 0, b""
        for chunk in response.iter_raw():
            self._clock.left()
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                raise McpError("MCP_TOO_LARGE")
            *lines, rest = (rest + chunk).split(b"\n")
            yield from lines
        yield rest

    def _answer(self, response: httpx.Response, wanted: int) -> dict[str, Any]:
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind == "application/json":
            return _message(b"\n".join(self._lines(response)))
        if kind != "text/event-stream":
            raise McpError("MCP_MALFORMED")
        data: list[bytes] = []
        for raw in self._lines(response):
            line = raw.rstrip(b"\r")
            if line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:
                message = _message(b"\n".join(data))
                if message.get("id") == wanted and "method" not in message:
                    return message
                data = []
        raise McpError("MCP_CLOSED")


def _message(raw: bytes) -> dict[str, Any]:
    try:
        found = json.loads(raw)
    except (ValueError, RecursionError):
        raise McpError("MCP_MALFORMED") from None
    if not isinstance(found, dict) or found.get("jsonrpc") != "2.0":
        raise McpError("MCP_MALFORMED")
    return found


def converse_http(entry: McpServerEntry, work: Mapping[str, Any], timeout_seconds: float,
                  allowed: Allowed | None = None) -> dict[str, Any]:
    if entry.url is None:  # pragma: no cover - the caller chooses by transport
        raise ExtensionError("MCP_SERVER_INVALID")
    token = named_values((entry.auth_env,))[entry.auth_env] if entry.auth_env else None
    if token is not None and (not token.isascii() or not token.isprintable()):
        raise ExtensionError("MCP_SERVER_ENV_MISSING")
    clock = Clock(timeout_seconds)
    try:
        with _client(timeout_seconds) as client:
            session = HttpSession(client, entry.url, token, clock)
            return converse(session.ask, session.open(), work, clock, allowed)
    except McpError as exc:
        raise ExtensionError(exc.code) from None
