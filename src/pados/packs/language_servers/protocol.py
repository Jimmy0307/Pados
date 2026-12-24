# SPDX-License-Identifier: AGPL-3.0-only
"""The Language Server Protocol as far as PADOS speaks it: frames, positions, and what a server may ask for.

Standard library only: a copy of this file runs inside the sandbox beside ``inside.py``, without the rest of PADOS.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

HEADER_MAX = 4096
MESSAGE_MAX = 16 * 1024 * 1024
TOTAL_MAX = 512 * 1024 * 1024  # of everything one server sends in one run
DEPTH_MAX = 60
ENCODINGS = ("utf-32", "utf-16", "utf-8")  # in the order PADOS prefers them; a server that names none means UTF-16
_LENGTH = re.compile(rb"[0-9]{1,9}")
_LINE_END = re.compile("\r\n|\n|\r")
METHOD_NOT_FOUND = -32601


class ProtocolError(Exception):
    """What the server sent is no message of the protocol. ``code`` is closed."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def frame(message: Mapping[str, Any]) -> bytes:
    body = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8", "replace")
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def _length(header: bytes) -> int:
    found: list[int] = []
    for line in header.split(b"\r\n"):
        name, colon, value = line.partition(b":")
        key, text = name.strip().lower(), value.strip()
        if key == b"content-length" and _LENGTH.fullmatch(text):
            found.append(int(text))
        elif not colon or key != b"content-type" or b"utf" not in text.lower():
            raise ProtocolError("HEADER_INVALID")
    if len(found) != 1:
        raise ProtocolError("HEADER_INVALID")
    if found[0] > MESSAGE_MAX:
        raise ProtocolError("MESSAGE_TOO_LARGE")
    return found[0]


def _too_deep(value: object) -> bool:
    level = [value]
    for _ in range(DEPTH_MAX):
        level = [item for part in level if isinstance(part, dict | list)
                 for item in (part.values() if isinstance(part, dict) else part) if isinstance(item, dict | list)]
        if not level:
            return False
    return True


def _no_constant(name: str) -> object:
    raise ValueError(name)


def message_of(body: bytes) -> dict[str, Any]:
    try:
        found = json.loads(body.decode("utf-8"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise ProtocolError("MESSAGE_NOT_JSON") from None
    if not isinstance(found, dict) or found.get("jsonrpc") != "2.0" or _too_deep(found):
        raise ProtocolError("MESSAGE_INVALID")
    return found


class Frames:
    """Bytes in, messages out, wherever the stream is cut."""

    def __init__(self) -> None:
        self._data, self._body, self._total = bytearray(), -1, 0

    def _header(self) -> bool:
        end = self._data.find(b"\r\n\r\n", 0, HEADER_MAX + 4)
        if end < 0:
            if len(self._data) > HEADER_MAX:
                raise ProtocolError("HEADER_INVALID")
            return False
        self._body = _length(bytes(self._data[:end]))
        del self._data[:end + 4]
        return True

    def feed(self, chunk: bytes) -> list[dict[str, Any]]:
        self._total += len(chunk)
        if self._total > TOTAL_MAX:
            raise ProtocolError("SERVER_SENT_TOO_MUCH")
        self._data += chunk
        found: list[dict[str, Any]] = []
        while self._body >= 0 or self._header():
            if len(self._data) < self._body:
                break
            body = bytes(self._data[:self._body])
            del self._data[:self._body]
            self._body = -1
            found.append(message_of(body))
        return found


# --- what a server may ask ---------------------------------------------------------------------------------------------
_NOTHING = frozenset({
    "client/registerCapability", "client/unregisterCapability", "window/workDoneProgress/create", "window/showMessageRequest",
    "workspace/semanticTokens/refresh", "workspace/inlayHint/refresh", "workspace/inlineValue/refresh",
    "workspace/codeLens/refresh", "workspace/diagnostic/refresh", "workspace/foldingRange/refresh"})


def answer_to(method: object, params: object, *, settings: Mapping[str, Any], folder: str) -> dict[str, Any]:
    """The answer to a request of the server, from a closed list. PADOS never edits, opens or runs anything for it."""
    if method == "workspace/configuration":
        items = params.get("items") if isinstance(params, dict) else None
        sections = [item.get("section") if isinstance(item, dict) else None for item in items[:1000]] if isinstance(items, list) else []
        return {"result": [settings.get(section) if isinstance(section, str) else None for section in sections]}
    if method == "workspace/workspaceFolders":
        return {"result": [{"uri": folder, "name": "project"}]}
    if method == "workspace/applyEdit":
        return {"result": {"applied": False, "failureReason": "PADOS changes no files"}}
    if method == "window/showDocument":
        return {"result": {"success": False}}
    if method in _NOTHING:
        return {"result": None}
    return {"error": {"code": METHOD_NOT_FOUND, "message": "not supported"}}


# --- positions ----------------------------------------------------------------------------------------------------------
def lines_of(text: str) -> list[str]:
    """The lines as the protocol counts them: only CR, LF and CRLF end one, not a form feed or U+2028."""
    return _LINE_END.split(text)


def units(text: str, encoding: str) -> int:
    """How long ``text`` is in the units of ``encoding``."""
    if encoding == "utf-32":
        return len(text)
    if encoding == "utf-16":
        return len(text) + sum(ord(ch) > 0xFFFF for ch in text)
    return len(text.encode("utf-8", "surrogatepass"))


def index_of(line: str, count: int, encoding: str) -> int:
    """Which character stands ``count`` units after the start of the line. Past the end means the end, as the protocol says."""
    if encoding == "utf-32":
        return min(count, len(line))
    name, size = ("utf-8", 1) if encoding == "utf-8" else ("utf-16-le", 2)
    before = line[:count].encode(name, "surrogatepass")[:count * size]  # no character is shorter than one unit
    return len(before.decode(name, "ignore"))  # half a character at the end does not count
