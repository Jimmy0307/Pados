# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in for llama-server, run as its own process: ``python server_script.py PORT MODEL_PATH CONTEXT``."""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

PORT, MODEL, CONTEXT = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
DOCUMENTS: dict[str, Any] = {
    "/health": {"status": "ok"}, "/v1/models": {"data": [{"id": "tiny"}]},
    "/props": {"model_path": MODEL, "default_generation_settings": {"n_ctx": CONTEXT}, "total_slots": 1,
               "build_info": "b13412-4fd791031"}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        data = json.dumps(DOCUMENTS.get(self.path, {})).encode()
        self.send_response(200 if self.path in DOCUMENTS else 404)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
