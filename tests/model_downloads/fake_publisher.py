# SPDX-License-Identifier: AGPL-3.0-only
"""SIMULATED publishers and a SIMULATED Ollama, as real HTTP servers on this computer."""
from __future__ import annotations

import hashlib
import http.client
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Reply = tuple[int, dict[str, str], bytes]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Publisher:
    """``pages`` answers by path. ``files`` answers ranges like a file server; ``cut`` ends the answer early once."""

    def __init__(self) -> None:
        self.pages: dict[str, Reply] = {}
        self.files: dict[str, bytes] = {}
        self.seen: list[tuple[str, str, dict[str, str]]] = []
        self.ranges, self.cut = True, 0
        self.port = 0

    def connect(self, _host: str) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)

    def reply(self, path: str, headers: dict[str, str]) -> Reply:
        if path in self.pages:
            return self.pages[path]
        data = self.files.get(path)
        if data is None:
            return 404, {}, b""
        wanted = headers.get("range", "")
        if not wanted or not self.ranges:
            return 200, {}, data
        first, _, last = wanted.removeprefix("bytes=").partition("-")
        end = int(last) if last else len(data) - 1
        return 206, {"Content-Range": f"bytes {first}-{end}/{len(data)}"}, data[int(first):end + 1]


def _handler(answer: Callable[[BaseHTTPRequestHandler, bytes], None]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _any(self) -> None:
            answer(self, self.rfile.read(int(self.headers.get("Content-Length") or 0)))

        do_GET = do_POST = _any  # noqa: N815

        def log_message(self, *_: object) -> None:
            pass

    return Handler


@contextmanager
def _serving(answer: Callable[[BaseHTTPRequestHandler, bytes], None]) -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(answer))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def publisher() -> Iterator[Publisher]:
    made = Publisher()

    def answer(handler: BaseHTTPRequestHandler, _body: bytes) -> None:
        headers = {key.lower(): value for key, value in handler.headers.items()}
        made.seen.append((handler.command, handler.path, headers))
        status, extra, data = made.reply(handler.path, headers)
        cut = 0
        if len(data) > 1:
            cut, made.cut = made.cut, 0
        handler.send_response(status)
        for key, value in {**extra, "Content-Length": str(len(data))}.items():
            handler.send_header(key, value)
        handler.end_headers()
        handler.wfile.write(data[:cut] if cut else data)

    with _serving(answer) as port:
        made.port = port
        yield made


@contextmanager
def ollama(lines: list[dict[str, Any]], listed: list[dict[str, Any]], *,
           before_line: Callable[[int], None] = lambda number: None) -> Iterator[tuple[str, list[Any]]]:
    asked: list[Any] = []

    def answer(handler: BaseHTTPRequestHandler, body: bytes) -> None:
        handler.send_response(200)
        handler.end_headers()
        if handler.path == "/api/tags":
            handler.wfile.write(json.dumps({"models": listed}).encode())
            return
        asked.append(json.loads(body))
        for number, line in enumerate(lines):
            before_line(number)
            try:
                handler.wfile.write(json.dumps(line).encode() + b"\n")
                handler.wfile.flush()
            except OSError:
                return

    with _serving(answer) as port:
        yield f"http://127.0.0.1:{port}", asked
