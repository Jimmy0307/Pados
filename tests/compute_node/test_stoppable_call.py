# SPDX-License-Identifier: AGPL-3.0-only
"""A model call that a person cancels hangs up on the runtime, so the runtime stops generating."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from pados.compute_node import line_stream
from pados.compute_node.backends import STOPPABLE_CALL, BackendError, OpenAICompatibleBackend, http_transport
from pados.compute_node.line_stream import CancelToken
from pados.compute_node.manifest import NodeCapability

ANSWER = json.dumps({"message": {"content": "hello"}, "done": True}).encode()


class Runtime:
    """One connection of a local model server: silent, or it answers."""

    def __init__(self, status: str = "200 OK", silent: bool = False) -> None:
        self.gone, self.asked = threading.Event(), threading.Event()
        self._status, self._silent = status, silent
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}/api/chat"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        connection, _ = self._listener.accept()
        with connection:
            connection.recv(65536)
            self.asked.set()
            if not self._silent:
                head = f"HTTP/1.1 {self._status}\r\ncontent-length: {len(ANSWER)}\r\n\r\n".encode()
                connection.sendall(head + ANSWER)
            try:
                while connection.recv(1024):
                    pass
            except OSError:
                pass
            self.gone.set()

    def close(self) -> None:
        self._listener.close()


@pytest.fixture
def token() -> Iterator[CancelToken]:
    made = CancelToken()
    bound = STOPPABLE_CALL.set(made)
    yield made
    STOPPABLE_CALL.reset(bound)


def test_a_stoppable_call_gives_the_same_answer(token: CancelToken) -> None:
    runtime = Runtime()
    assert http_transport()("POST", runtime.url, {"q": 1}, 5.0) == (200, json.loads(ANSWER))
    runtime.close()


def test_cancelling_hangs_up_on_a_silent_runtime(token: CancelToken) -> None:
    runtime = Runtime(silent=True)
    threading.Thread(target=lambda: (runtime.asked.wait(5), token.cancel()), daemon=True).start()
    began = time.monotonic()
    with pytest.raises(BackendError) as raised:
        http_transport()("POST", runtime.url, {"q": 1}, 30.0)
    assert raised.value.code == "CANCELLED" and time.monotonic() - began < 5
    assert runtime.gone.wait(5)
    runtime.close()


def test_the_time_limit_and_error_answers_keep_their_codes(token: CancelToken) -> None:
    slow, broken = Runtime(silent=True), Runtime(status="503 Service Unavailable")
    for runtime, code, limit in ((slow, "BACKEND_TIMEOUT", 0.3), (broken, "BACKEND_HTTP_503", 5.0)):
        with pytest.raises(BackendError) as raised:
            http_transport()("POST", runtime.url, {}, limit)
        assert raised.value.code == code
        runtime.close()


class _Connecting(http.client.HTTPConnection):
    """Somebody stops the call while it still connects. What is sent then is written down."""

    stop: Callable[[], None]
    sent: list[str]

    def connect(self) -> None:
        super().connect()
        self.stop()

    def request(self, *_: Any, **__: Any) -> None:
        self.sent.append("request")
        raise AssertionError("SENT")


@pytest.mark.parametrize("how", ["person", "deadline"])
def test_what_is_stopped_while_it_connects_sends_nothing(monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    runtime, stop, sent = Runtime(silent=True), CancelToken(), []
    limit = 0.1 if how == "deadline" else 30.0
    connection = _Connecting("127.0.0.1", int(runtime.url.split(":")[2].split("/")[0]), timeout=5)
    connection.sent, connection.stop = sent, stop.cancel if how == "person" else lambda: time.sleep(0.5)
    monkeypatch.setattr(line_stream, "_connection", lambda _endpoint: (connection, ""))
    with pytest.raises(BackendError) as raised:
        list(line_stream.post_lines("http://127.0.0.1:1", "/v1", {"q": "text"}, timeout_seconds=limit, cancel=stop,
                                    on_sent=lambda: sent.append("told")))
    assert raised.value.code == {"person": "CANCELLED", "deadline": "BACKEND_TIMEOUT"}[how] and sent == []
    runtime.close()


def test_what_was_stopped_before_does_not_even_connect(token: CancelToken) -> None:
    token.cancel()
    with pytest.raises(BackendError, match="CANCELLED"):
        http_transport()("POST", "http://127.0.0.1:9/api", {}, 5.0)


class _OnlyJson(BaseHTTPRequestHandler):
    """A runtime that keeps to HTTP: it gives JSON, and says 406 to a client that does not take JSON."""

    def log_message(self, *_: Any) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802 - name of the standard library
        self.rfile.read(int(self.headers["content-length"]))
        takes = any(kind in self.headers.get("accept", "*/*") for kind in ("application/json", "*/*"))
        answer = {"embedding": [1.0, 2.0]} if self.path.endswith("embeddings") else {"message": {"content": "hello"}}
        body = json.dumps({"data": [answer], "choices": [answer]}).encode()
        self.send_response(200 if takes else 406)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.mark.parametrize("capability", [NodeCapability.LOCAL_INFERENCE, NodeCapability.EMBEDDING])
def test_a_runtime_that_gives_only_json_is_asked_for_json(token: CancelToken, capability: NodeCapability) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OnlyJson)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        done = OpenAICompatibleBackend("b", f"http://127.0.0.1:{server.server_address[1]}").run(
            capability, "m", {"text": "q", "messages": [{"role": "user", "content": "q"}]}, max_output_tokens=5, timeout_seconds=5)
    finally:
        server.shutdown()
        server.server_close()
    assert done.content in ("hello", '{"embedding": [1.0, 2.0]}')
