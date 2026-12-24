# SPDX-License-Identifier: AGPL-3.0-only
"""SIMULATED: a real HTTP server on this computer that speaks the OpenAI-compatible images endpoint. No model makes
anything here; it sends back whatever the test prepared."""
from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from tests.pictures.picture_samples import png


class FakeImageServer:
    def __init__(self, picture: bytes | None = None, *, answer: Any = None, status: int = 200, drip: float = 0) -> None:
        body = {"created": 1, "data": [{"b64_json": base64.b64encode(picture or png(64, 64)).decode()}]}
        self.answer = json.dumps(body if answer is None else answer).encode()
        self.status, self.drip = status, drip
        self.requests: list[dict[str, Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                self._send(200, b'{"data": [{"id": "sd-turbo"}]}')

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "body": body, "key": self.headers.get("Authorization")})
                self._send(fake.status, fake.answer)

            def _send(self, status: int, data: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                if status in (301, 302, 307):
                    self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                self.end_headers()
                try:
                    for start in range(0, len(data), 40 if fake.drip and self.command == "POST" else len(data) or 1):
                        self.wfile.write(data[start:start + 40] if fake.drip and self.command == "POST" else data)
                        self.wfile.flush()
                        time.sleep(fake.drip if self.command == "POST" else 0)
                except OSError:
                    return  # the caller hung up, which some tests want

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self) -> FakeImageServer:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()
