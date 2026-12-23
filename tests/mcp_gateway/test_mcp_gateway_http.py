"""Streamable HTTP: only the registered address, bounded, and the token stays inside."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from mcp_gateway_support import PROJECT

import pados.mcp_gateway.http_client as http_client
from pados.extensions.store import ExtensionError
from pados.mcp_gateway.connect import call_tool, discover
from pados.mcp_gateway.registry import ServerStore, usable

ADD = {"name": "add", "description": "Add.", "inputSchema": {"type": "object"}}
SECRET = "correct-horse-battery-staple"
Reply = Callable[[dict[str, Any], httpx.Request], httpx.Response]


def answer(message: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"initialize": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "web"}},
                              "tools/list": {"tools": [ADD]},
                              "tools/call": {"content": [{"type": "text", "text": f"token {SECRET}"}]}}[message["method"]]
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def good(message: dict[str, Any], request: httpx.Request) -> httpx.Response:
    if "id" not in message:
        return httpx.Response(202)
    if message["method"] == "initialize":
        return httpx.Response(200, json=answer(message), headers={"Mcp-Session-Id": "abc"})
    assert request.headers["mcp-session-id"] == "abc" and request.headers["mcp-protocol-version"] == "2025-06-18"
    events = b': hello\r\n\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\n'
    return httpx.Response(200, content=events + b"event: message\r\ndata: " + json.dumps(answer(message)).encode()
                          + b"\r\n\r\n", headers={"Content-Type": "text/event-stream"})


@pytest.fixture
def web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[Reply], ServerStore]:
    def use(reply: Reply) -> ServerStore:
        def handle(request: httpx.Request) -> httpx.Response:
            assert str(request.url) == "https://mcp.example.test/mcp"
            assert request.headers["authorization"] == f"Bearer {SECRET}"
            return reply(json.loads(request.content), request)

        monkeypatch.setattr(http_client, "_client", lambda timeout: httpx.Client(
            transport=httpx.MockTransport(handle), follow_redirects=False, trust_env=False))
        store = ServerStore(tmp_path)
        store.add("web", project_ids=(PROJECT,), url="https://mcp.example.test/mcp", auth_env="WEB_TOKEN")
        return store

    monkeypatch.setenv("WEB_TOKEN", SECRET)
    return use


def test_a_call_over_http_does_not_show_the_token(web: Callable[[Reply], ServerStore], tmp_path: Path) -> None:
    store = web(good)
    entry = discover(store, "web")
    [tool] = entry.tools
    store.approve_tool("web", "add", tool.digest)
    entry = store.get("web")
    result = call_tool(entry, usable(entry, "add"), {}, 5)
    assert result["content"] == [{"type": "text", "text": "token [REDACTED]"}]
    assert SECRET not in (tmp_path / "mcp-servers.json").read_text(encoding="utf-8")


@pytest.mark.parametrize(("reply", "code"), [
    (lambda m, r: httpx.Response(302, headers={"Location": "http://169.254.169.254/"}), "MCP_HTTP_STATUS"),
    (lambda m, r: httpx.Response(401), "MCP_HTTP_UNAUTHORISED"), (lambda m, r: httpx.Response(500), "MCP_HTTP_STATUS"),
    (lambda m, r: httpx.Response(200, text="<html>"), "MCP_MALFORMED"),
    (lambda m, r: httpx.Response(200, content=b"x" * 5_000_000, headers={"Content-Type": "application/json"}),
     "MCP_TOO_LARGE"),
    (lambda m, r: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": {"message": SECRET}}), "MCP_RPC_ERROR"),
    (lambda m, r: httpx.Response(200, content=b"data: x", headers={"Content-Type": "text/event-stream"}), "MCP_CLOSED"),
], ids=range(7))
def test_bad_answers(web: Callable[[Reply], ServerStore], reply: Reply, code: str) -> None:
    with pytest.raises(ExtensionError) as caught:
        discover(web(reply), "web")
    assert caught.value.code == code


def test_an_unreachable_server(web: Callable[[Reply], ServerStore]) -> None:
    def down(message: dict[str, Any], request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(SECRET)

    with pytest.raises(ExtensionError) as caught:
        discover(web(down), "web")
    assert str(caught.value) == "MCP_HTTP_UNREACHABLE" and caught.value.__cause__ is None
