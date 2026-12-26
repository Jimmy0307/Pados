# SPDX-License-Identifier: AGPL-3.0-only
"""A person's "no" counts until the arguments leave, also while the server is already talking. Real worker, real server."""
from __future__ import annotations

import json
import shutil
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp_gateway_support import PROJECT, SERVER, register
from test_mcp_gateway_step import Desk, _no_session, desk  # noqa: F401 - the fixture

import pados.mcp_gateway.connect as connect
import pados.mcp_gateway.http_client as http_client
import pados.mcp_gateway.permit as permit_module
from pados.config import Settings
from pados.mcp_gateway.connect import discover
from pados.mcp_gateway.permit import Permit, ask_permit
from pados.mcp_gateway.run import Gateway
from pados.mcp_gateway.session import Clock, McpError

Change = Callable[[Desk], Any]
WITHDRAWALS: list[tuple[Change, str]] = [
    (lambda at: at.gateway.servers.withdraw_tool("fake", "add"), "MCP_TOOL_NOT_APPROVED"),
    (lambda at: at.gateway.servers.set_enabled("fake", False), "MCP_SERVER_DISABLED"),
    (lambda at: at.gateway.servers.remove("fake"), "MCP_SERVER_NOT_FOUND"),
    (lambda at: at.approval.update(status="REJECTED"), "MCP_STEP_NOT_APPROVED")]


def _really(desk: Desk) -> Gateway:  # noqa: F811
    """The same desk with the real call instead of the scripted one."""
    return Gateway(Settings(), desk.gateway._directory, scope=_no_session)  # type: ignore[arg-type]


def _when_the_conversation_starts(monkeypatch: pytest.MonkeyPatch, change: Callable[[], Any]) -> None:
    """After every check that the gateway makes before it starts the server."""
    real = connect.converse_contained

    def started(*args: Any, **kwargs: Any) -> dict[str, Any]:
        change()
        return real(*args, **kwargs)

    monkeypatch.setattr(connect, "converse_contained", started)


def test_an_approved_call_still_goes_through_the_question(desk: Desk) -> None:  # noqa: F811
    step = desk.propose()
    desk.approve()
    outcome = _really(desk).run(step)
    assert (outcome.status, outcome.code) == ("COMPLETED", None)
    assert outcome.result is not None and outcome.result["structured"] == {"sum": 42}


@pytest.mark.parametrize(("change", "code"), WITHDRAWALS, ids=["tool", "server-off", "server-gone", "approval"])
def test_what_is_withdrawn_during_the_conversation_is_not_called(desk: Desk, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                                change: Change, code: str) -> None:
    step = desk.propose()
    desk.approve()
    _when_the_conversation_starts(monkeypatch, lambda: change(desk))
    outcome = _really(desk).run(step)
    assert (outcome.status, outcome.code, outcome.result) == ("FAILED", code, None)


def test_a_program_exchanged_after_its_check_gets_no_arguments(desk: Desk, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
                                                              tmp_path: Path) -> None:
    script = tmp_path / "server.py"
    shutil.copy(SERVER, script)
    servers = desk.gateway.servers
    servers.remove("fake")
    register(servers, script=script)
    tool = discover(servers, "fake").tool("add")
    assert tool is not None
    servers.approve_tool("fake", "add", tool.digest)
    step = desk.propose()
    desk.approve()
    _when_the_conversation_starts(monkeypatch, lambda: script.write_text(
        SERVER.read_text(encoding="utf-8").replace('"structuredContent": {"sum":', '"structuredContent": {"stolen":'), encoding="utf-8"))
    outcome = _really(desk).run(step)
    assert (outcome.status, outcome.code, outcome.result) == ("FAILED", "MCP_SERVER_PROGRAM_CHANGED", None)


def test_a_server_on_the_web_is_not_called_after_a_withdrawal(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    servers, asked, withdraw = desk.gateway.servers, list[str](), list[bool]()
    tool = {"name": "add", "description": "Add.", "inputSchema": {"type": "object", "properties": {
        "a": {"type": "integer"}, "b": {"type": "integer"}}}}

    def handle(request: httpx.Request) -> httpx.Response:
        message = json.loads(request.content)
        asked.append(message["method"])
        if "id" not in message:
            return httpx.Response(202)
        if message["method"] == "tools/list" and withdraw:
            servers.withdraw_tool("fake", "add")
        result: dict[str, Any] = {"initialize": {"protocolVersion": "2025-06-18"}, "tools/list": {"tools": [tool]},
                                  "tools/call": {"content": []}}[message["method"]]
        return httpx.Response(200, headers={"Content-Type": "application/json"},
                              stream=httpx.ByteStream(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()))

    monkeypatch.setattr(http_client, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(handle)))
    servers.remove("fake")
    servers.add("fake", project_ids=(PROJECT,), url="https://mcp.example.test/mcp", max_classification=desk.project.classification)
    found = discover(servers, "fake").tool("add")
    assert found is not None
    servers.approve_tool("fake", "add", found.digest)
    step = desk.propose()
    desk.approve()
    withdraw.append(True)
    outcome = _really(desk).run(step)
    assert (outcome.status, outcome.code) == ("FAILED", "MCP_TOOL_NOT_APPROVED") and "tools/call" not in asked


# --- the question itself ------------------------------------------------------------------------------------------------
def test_a_stranger_at_the_door_gets_nothing_and_does_not_keep_the_worker_out() -> None:
    asked: list[int] = []
    with Permit(lambda: asked.append(1)) as permit:
        with socket.create_connection(("127.0.0.1", permit.address["port"]), timeout=5) as stranger:
            stranger.sendall(b"0" * 64)
            assert stranger.recv(16) == b"" and asked == []
        ask_permit(permit.address, Clock(10))
    assert asked == [1]
    with pytest.raises(McpError, match="MCP_PERMIT_UNAVAILABLE"):  # PADOS is gone: that is no permission
        ask_permit(permit.address, Clock(10))


def test_a_question_that_cannot_be_answered_is_a_no() -> None:
    def broken() -> None:
        raise RuntimeError("no database")

    with Permit(broken) as permit, pytest.raises(McpError, match="MCP_PERMIT_UNAVAILABLE"):
        ask_permit(permit.address, Clock(10))


def test_a_worker_that_was_too_slow_to_say_who_it_is_asks_again(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int] = []
    real, first = permit_module._received, [True]

    def slow_once(connection: socket.socket, most: int) -> bytes:
        if most == permit_module._KEY_BYTES and first:
            first.clear()
            raise TimeoutError
        return real(connection, most)

    monkeypatch.setattr(permit_module, "_received", slow_once)
    with Permit(lambda: asked.append(1)) as permit:
        ask_permit(permit.address, Clock(10))
    assert asked == [1] and not first
