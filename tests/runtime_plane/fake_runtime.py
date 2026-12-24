# SPDX-License-Identifier: AGPL-3.0-only
"""A small HTTP stand-in that streams like Ollama or an OpenAI-compatible server and notices when its client leaves."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class FakeRuntime:
    pieces: tuple[str, ...] = ("Hello", " world")
    delay: float = 0.0
    silent_seconds: float = 0.0  # before the response headers, as while a model loads
    status: int = 200
    finish: str = "stop"
    usage: bool = True
    thinking: str = ""
    cut: bool = False  # end the stream without its last record
    model: str = "tiny:1b"
    digest: str = "a" * 64
    version: str = "0.40.0"
    model_path: str = ""
    context: int = 8192
    failures: int = 0  # answer this many chat calls with 503 first
    abilities: list[str] | None = None  # what Ollama's /api/show lists; None as an old version answers
    modalities: dict[str, bool] | None = None  # what llama.cpp's /props says about a projector file
    requests: list[dict[str, Any]] = field(default_factory=list)
    client_left: threading.Event = field(default_factory=threading.Event)

    def __enter__(self) -> FakeRuntime:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def _documents(self) -> dict[str, Any]:
        return {"/api/version": {"version": self.version},
                "/api/tags": {"models": [{"name": self.model, "digest": self.digest, "size": 1000,
                                          "details": {"family": "tiny", "format": "gguf"}}]},
                "/api/ps": {"models": []}, "/health": {"status": "ok"}, "/v1/models": {"data": [{"id": self.model}]},
                "/props": {"model_path": self.model_path, "default_generation_settings": {"n_ctx": self.context},
                           "total_slots": 1, "build_info": "b13412-4fd791031",
                           **({"modalities": self.modalities} if self.modalities is not None else {})}}

    def lines(self, ollama: bool) -> list[bytes]:
        if ollama:
            records: list[dict[str, Any]] = [{"message": {"thinking": self.thinking}}] if self.thinking else []
            records += [{"message": {"content": piece}} for piece in self.pieces]
            counts = {"prompt_eval_count": 7, "eval_count": len(self.pieces)} if self.usage else {}
            records += [] if self.cut else [{"done": True, "done_reason": self.finish, "message": {"content": ""}, **counts}]
            return [json.dumps(item).encode() + b"\n" for item in records]
        chunks: list[dict[str, Any]] = [{"choices": [{"delta": {"reasoning_content": self.thinking}}]}] if self.thinking else []
        chunks += [{"choices": [{"delta": {"content": piece}}]} for piece in self.pieces]
        chunks += [] if self.cut else [{"choices": [{"delta": {}, "finish_reason": self.finish}]}]
        if self.usage and not self.cut:
            chunks.append({"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": len(self.pieces)}})
        done = [] if self.cut else [b"data: [DONE]\n\n"]
        return [b"data: " + json.dumps(item).encode() + b"\n\n" for item in chunks] + done

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        runtime = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                return

            def _json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                body = runtime._documents().get(self.path)
                self._json(200 if body is not None else 404, body or {})

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    self._json(200, {"details": {}, **({"capabilities": runtime.abilities} if runtime.abilities is not None else {})})
                    return
                runtime.requests.append({"path": self.path, "body": body, "headers": dict(self.headers)})
                if runtime.failures > 0:
                    runtime.failures -= 1
                    self._json(503, {"error": "busy"})
                    return
                if runtime.status != 200:
                    self._json(runtime.status, {"error": "refused with a private path"})
                    return
                time.sleep(runtime.silent_seconds)
                try:
                    self.send_response(200)
                    self.end_headers()
                    for line in runtime.lines(self.path.startswith("/api/")):
                        self.wfile.write(line)
                        self.wfile.flush()
                        time.sleep(runtime.delay)
                except OSError:
                    runtime.client_left.set()

        return Handler
