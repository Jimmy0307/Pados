# SPDX-License-Identifier: AGPL-3.0-only
"""Frames however they are cut, hostile messages, the closed list of answers, and positions in three encodings."""
from __future__ import annotations

import json
from typing import Any

import pytest

from pados.packs.language_servers import protocol
from pados.packs.language_servers.protocol import (
    Frames,
    ProtocolError,
    answer_to,
    frame,
    index_of,
    lines_of,
    units,
)

ONE, TWO = {"id": 1, "result": "你好 😀"}, {"method": "x", "params": {}}
WIRE = frame(ONE) + frame(TWO)


def _short(wire: bytes) -> str:
    return repr(wire)[2:40]


@pytest.mark.parametrize("size", [1, 2, 7, 30, 10_000])
def test_messages_are_the_same_however_the_stream_is_cut(size: int) -> None:
    frames = Frames()
    found = [message for at in range(0, len(WIRE), size) for message in frames.feed(WIRE[at:at + size])]
    assert found == [{"jsonrpc": "2.0", **ONE}, {"jsonrpc": "2.0", **TWO}]


@pytest.mark.parametrize("wire", [
    b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}", b"Content-Type: utf-8\r\n\r\n{}", b"Content-Length: -2\r\n\r\n{}", b"Content-Length: 2_0\r\n\r\n{}",
    b"Content-Length: 0x2\r\n\r\n{}", b"Transfer: 1\r\nContent-Length: 2\r\n\r\n{}", b"Content-Type: x; charset=latin-1\r\nContent-Length: 2\r\n\r\n{}",
    b"X" * 5000, b"\r\n\r\n", b"Content-Length: 99999999999999\r\n\r\n"], ids=_short)
def test_a_header_that_is_not_exactly_one_length_is_refused(wire: bytes) -> None:
    with pytest.raises(ProtocolError, match="HEADER_INVALID"):
        Frames().feed(wire)


def test_a_huge_message_is_refused_before_it_arrives(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ProtocolError, match="MESSAGE_TOO_LARGE"):
        Frames().feed(b"Content-Length: %d\r\n\r\n" % (protocol.MESSAGE_MAX + 1))
    monkeypatch.setattr(protocol, "TOTAL_MAX", 100)
    with pytest.raises(ProtocolError, match="SERVER_SENT_TOO_MUCH"):
        frames = Frames()
        for _ in range(10):
            frames.feed(frame(ONE))


@pytest.mark.parametrize("body", [
    b"[]", b"5", b"{}", b'{"jsonrpc":"1.0"}', b'{"jsonrpc":"2.0","a":NaN}', b"\xff\xfe", b'{"jsonrpc":"2.0",', b"[" * 100_000,
    b'{"jsonrpc":"2.0","a":' + b"[" * 70 + b"]" * 70 + b"}", b'{"jsonrpc":"2.0","a":' + b"9" * 5000 + b"}"], ids=_short)
def test_a_body_that_is_no_message_is_refused(body: bytes) -> None:
    with pytest.raises(ProtocolError, match="MESSAGE_"):
        Frames().feed(b"Content-Length: %d\r\n\r\n" % len(body) + body)


def _answer(method: object, params: object = None) -> dict[str, Any]:
    return answer_to(method, params, settings={"python": {"a": 1}}, folder="file:///p")


def test_a_server_gets_only_answers_from_the_closed_list() -> None:
    items = {"items": [{"section": "python"}, {"section": "other"}, {}, 5, {"section": ["python"]}]}
    assert _answer("workspace/configuration", items) == {"result": [{"a": 1}, None, None, None, None]}
    assert _answer("workspace/configuration", 5) == {"result": []}
    assert _answer("workspace/applyEdit", {"edit": {}})["result"]["applied"] is False
    assert _answer("window/showDocument", {"uri": "https://example.invalid"}) == {"result": {"success": False}}
    assert _answer("client/registerCapability") == {"result": None}
    for method in ("workspace/executeCommand", "terminal/run", None, ["x"], {"x": 1}):
        assert _answer(json.dumps(method) if isinstance(method, list | dict) else method)["error"]["code"] == -32601


@pytest.mark.parametrize("encoding", protocol.ENCODINGS)
def test_a_position_goes_there_and_back(encoding: str) -> None:
    line = "a = '你好 😀👍🏽' + b\t\u0301é"
    for index in range(len(line) + 1):
        assert index_of(line, units(line[:index], encoding), encoding) == index
    assert index_of(line, 10_000, encoding) == len(line)


def test_utf_16_counts_an_emoji_twice_and_the_middle_of_one_is_its_start() -> None:
    assert (units("😀", "utf-16"), units("你", "utf-16"), units("😀", "utf-8"), units("你", "utf-8")) == (2, 1, 4, 3)
    assert index_of("😀x", 1, "utf-16") == 0 and index_of("😀x", 2, "utf-16") == 1


def test_only_the_three_line_ends_of_the_protocol_end_a_line() -> None:
    assert lines_of("a\r\nb\rc\nd\u2028e\ff\x85g") == ["a", "b", "c", "d\u2028e\ff\x85g"]
