"""Every kind of message the server sends fits the schema the protocol's authors published."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from mcp_server_support import MINE, connect, spec_problems

from pados.mcp_server.protocol import MAX_REQUEST_BYTES, PROTOCOL_VERSIONS
from pados.mcp_server.serve import run_loop

RESPONSE = {"2025-06-18": ("JSONRPCResponse", "JSONRPCError"),
            "2025-11-25": ("JSONRPCResultResponse", "JSONRPCErrorResponse")}


@pytest.mark.parametrize("version", PROTOCOL_VERSIONS)
def test_messages_fit_the_published_schema(tmp_path: Path, version: str) -> None:
    client = connect(tmp_path)
    good, bad = RESPONSE[version]
    first = client.start(version)
    assert first["result"]["protocolVersion"] == version
    listing, answer = client.ask("tools/list"), client.ask("tools/call", {"name": "list_goals",
                                                                          "arguments": {"project_id": MINE}})
    refused = client.ask("tools/call", {"name": "list_goals", "arguments": {}})
    assert refused["result"]["isError"] is True
    for message, kind in ((first, "InitializeResult"), (listing, "ListToolsResult"), (answer, "CallToolResult"),
                          (refused, "CallToolResult"), (client.ask("ping"), "EmptyResult")):
        assert spec_problems(version, good, message) == []
        assert spec_problems(version, kind, message["result"]) == []
    assert spec_problems(version, bad, client.ask("resources/list")) == []


def test_the_schema_check_can_fail() -> None:
    assert spec_problems("2025-11-25", "CallToolResult", {"content": "text"})
    assert spec_problems("2025-11-25", "Tool", {"name": "x"})
    assert spec_problems("2025-06-18", "InitializeResult", {"protocolVersion": 1})


def test_an_unknown_version_is_answered_with_the_newest_known(tmp_path: Path) -> None:
    assert connect(tmp_path).start("1999-01-01")["result"]["protocolVersion"] == PROTOCOL_VERSIONS[0]


@pytest.mark.parametrize(("line", "number"), [
    (b"{", -32700), (b"\xff\xfe", -32700), (b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}', -32700),
    (b"[" * 100_000, -32700), (b"[]", -32600), (b'{"id":1,"method":"ping"}', -32600),
    (b'{"jsonrpc":"2.0","id":1}', -32600), (b'{"jsonrpc":"2.0","id":true,"method":"ping"}', -32600),
    (b'{"jsonrpc":"2.0","id":{},"method":"ping"}', -32600), (b'{"jsonrpc":"2.0","id":1,"method":"ping","params":[]}', -32602),
    (b'{"jsonrpc":"2.0","id":1,"method":"initialize"}', -32602), (b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}', -32600),
], ids=range(12))
def test_broken_messages(tmp_path: Path, line: bytes, number: int) -> None:
    reply = connect(tmp_path).server.handle(line)
    assert reply is not None
    message = json.loads(reply)
    assert message["error"]["code"] == number
    assert spec_problems("2025-11-25", "JSONRPCErrorResponse", message) == []


def test_answers_and_notifications_get_no_reply(tmp_path: Path) -> None:
    server = connect(tmp_path).server
    assert server.handle(b'{"jsonrpc":"2.0","id":1,"result":{}}') is None
    assert server.handle(b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":1}}') is None


def test_the_loop_survives_a_message_that_is_too_large(tmp_path: Path) -> None:
    server, sink = connect(tmp_path).server, io.BytesIO()
    source = io.BytesIO(b"x" * (MAX_REQUEST_BYTES * 2 + 7) + b"\n\n" + b'{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
    run_loop(server, source, sink)
    first, second = [json.loads(line) for line in sink.getvalue().splitlines()]
    assert first["error"]["message"] == "Request too large" and second == {"jsonrpc": "2.0", "id": 9, "result": {}}
