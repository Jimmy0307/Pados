# SPDX-License-Identifier: AGPL-3.0-only
"""A model call that a person cancels hangs up on the runtime, so the runtime stops generating."""
from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator

import pytest

from pados.compute_node.backends import STOPPABLE_CALL, BackendError, http_transport
from pados.compute_node.line_stream import CancelToken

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
