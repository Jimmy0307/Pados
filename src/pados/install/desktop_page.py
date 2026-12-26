# SPDX-License-Identifier: AGPL-3.0-only
"""The page that shows what the launcher is doing: one small server on 127.0.0.1, for one start.

Its address has a random part, so no other page can read it, and it ends when the browser was sent on. It answers two
GET requests and never takes any input."""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import threading
import time
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any

from pados.install.desktop_texts import PAGE

_WAIT_FOR_BROWSER = 600.0  # after the end, for a browser that opens slowly or an error that a person reads
_AFTER_DELIVERY = 5.0


class ProgressPage:
    def __init__(self, stop: Path) -> None:
        self._state: dict[str, Any] = {"state": "WORKING", "step": "start"}
        self._lock, self._delivered, self._stop = threading.Lock(), threading.Event(), stop
        self._path = f"/{secrets.token_urlsafe(24)}"
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}{self._path}"

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        page = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name that http.server calls
                host = page.address.split("/")[2]  # another name for this address is another site
                if self.headers.get("Host") != host or self.path not in {page._path, page._path + "/state"}:
                    self.send_error(404)
                elif self.path == page._path:
                    self._answer("text/html; charset=utf-8", PAGE.encode("utf-8"))
                else:
                    state = page._read()
                    self._answer("application/json", json.dumps(state).encode("utf-8"))
                    if state["state"] in {"READY", "FAILED"}:
                        page._delivered.set()

            def _answer(self, kind: str, body: bytes) -> None:
                self.send_response(200)
                for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                                    ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff"),
                                    ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src "
                                     "'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - no log: the path is a secret
                return

        return Handler

    def _read(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **state: Any) -> None:
        with self._lock:
            self._state = state

    def step(self, name: str) -> None:
        self._set(state="WORKING", step=name)

    def finish(self, address: str, problem: str | None, moved: Mapping[str, int] | None = None,
               place: Mapping[str, Any] | None = None) -> None:
        """``moved``: the port PADOS had and the one it has now, when the person was not told yet. ``place``: the data is at a
        new place (``moved_home.notice``)."""
        self._set(state="READY", address=address, problem=problem, moved=moved, place=place)

    @property
    def was_seen(self) -> bool:
        """A browser took the last state."""
        return self._delivered.is_set()

    def fail(self, code: str, detail: str, logs: str) -> None:
        self._set(state="FAILED", code=code, detail=detail, logs=logs)

    def __enter__(self) -> ProgressPage:
        with contextlib.suppress(PermissionError):  # a folder of administrators: this page is what says so
            self._stop.unlink(missing_ok=True)
        self._thread.start()
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        deadline = time.monotonic() + (_WAIT_FOR_BROWSER if error is None else 0)
        while time.monotonic() < deadline and not os.path.exists(self._stop) and not self._delivered.wait(0.5):
            continue
        if self._delivered.is_set():
            time.sleep(_AFTER_DELIVERY)
        self._server.shutdown()
        self._server.server_close()
