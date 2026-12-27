# SPDX-License-Identifier: AGPL-3.0-only
"""One HTTP POST whose answer arrives line by line and can be stopped from another thread at any moment.

Stopping matters more than anything else here: a local model stops generating only when its client goes away, and that
must work while the runtime is still silent (loading the model, reading the prompt). ``httpx`` gives no handle on the
connection before the response headers arrive, so this uses the standard library's client over a socket it can leave.
Redirects are never followed, proxies are never used and the endpoint must be private.
"""
from __future__ import annotations

import http.client
import io
import json
import socket
import ssl
import threading
from collections.abc import Callable, Iterator, Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pados.compute_node.backends import BackendError
from pados.compute_node.config import private_http_url
from pados.enterprise.secrets import SecretValue

CONNECT_SECONDS = 5.0
POLL_SECONDS = 0.1
MAX_LINE_BYTES = 1 << 20
CANCELLED, BACKEND_TIMEOUT = "CANCELLED", "BACKEND_TIMEOUT"


class CancelToken:
    """Stops a call from any thread. The first reason wins. A child also stops with its parent, never the reverse."""

    def __init__(self, parent: CancelToken | None = None) -> None:
        self._parent = parent
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._reason: str | None = None

    @property
    def reason(self) -> str | None:
        with self._lock:
            own = self._reason
        return own or (self._parent.reason if self._parent is not None else None)

    @property
    def cancelled(self) -> bool:
        return self._event.is_set() or (self._parent is not None and self._parent.cancelled)

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)

    def cancel(self, reason: str = CANCELLED) -> None:
        with self._lock:
            self._reason = self._reason or reason
        self._event.set()


class _Reader(io.RawIOBase):
    """Socket reads that notice a stop. A blocked read is not interrupted by a shutdown on Windows, so it is polled."""

    def __init__(self, connection: socket.socket, cancel: CancelToken) -> None:
        self._connection, self._cancel = connection, cancel

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self._cancel.cancelled:
            try:
                return self._connection.recv_into(buffer)
            except TimeoutError:
                continue
        raise ConnectionAbortedError("STOPPED")


class _StoppableSocket:
    """The three socket methods ``http.client`` uses after connecting."""

    def __init__(self, connection: socket.socket, cancel: CancelToken) -> None:
        self._connection, self._cancel = connection, cancel
        self.sendall = connection.sendall

    def close(self) -> None:
        """``http.client`` closes early, while the answer is still being read. ``post_lines`` closes the real socket."""

    def makefile(self, _mode: str) -> io.BufferedReader:
        self._connection.settimeout(POLL_SECONDS)
        return io.BufferedReader(_Reader(self._connection, self._cancel))


def _connection(endpoint: str) -> tuple[http.client.HTTPConnection, str]:
    if private_http_url(endpoint) is None:
        raise BackendError("ENDPOINT_NOT_PRIVATE")
    parsed = urlsplit(endpoint)
    host = parsed.hostname or ""
    if parsed.scheme == "https":
        secure = http.client.HTTPSConnection(host, parsed.port, timeout=CONNECT_SECONDS,
                                             context=ssl.create_default_context())
        return secure, parsed.path.rstrip("/")
    return http.client.HTTPConnection(host, parsed.port, timeout=CONNECT_SECONDS), parsed.path.rstrip("/")


def _error_code(response: http.client.HTTPResponse) -> str:
    body = response.read(4096).lower()
    if response.status == 404 or (b"model" in body and b"not found" in body):
        return "MODEL_NOT_FOUND"
    return f"BACKEND_HTTP_{response.status}"


def _go_on(stop: CancelToken) -> None:
    if stop.cancelled:
        raise ConnectionAbortedError("STOPPED")


def post_lines(endpoint: str, path: str, body: Mapping[str, Any], *, timeout_seconds: float, cancel: CancelToken,
               credential: SecretValue | None = None, on_sent: Callable[[], None] = lambda: None,
               accept: str = "text/event-stream, application/x-ndjson") -> Iterator[bytes]:
    """The lines of the answer. ``timeout_seconds`` bounds the WHOLE call, not one read.

    ``on_sent`` runs when the connection stands and the request leaves: before that, nothing reached the runtime.

    Raises ``BackendError``: the token's reason when the call was stopped, otherwise a closed transport code."""
    connection, prefix = _connection(endpoint)
    stop = CancelToken(cancel)  # the deadline ends this call only; the caller may still ask another model
    headers = {"content-type": "application/json", "accept": accept}
    if credential is not None:
        headers["authorization"] = f"Bearer {credential.reveal()}"
    deadline = threading.Timer(timeout_seconds, stop.cancel, (BACKEND_TIMEOUT,))
    deadline.daemon = True
    deadline.start()
    opened: socket.socket | None = None
    try:
        _go_on(stop)
        connection.connect()
        opened = connection.sock
        _go_on(stop)  # connecting takes seconds, and nothing was sent yet
        connection.sock = _StoppableSocket(opened, stop)  # the deadline above ends a silent runtime
        on_sent()
        connection.request("POST", prefix + path, json.dumps(body).encode("utf-8"), headers)
        response = connection.getresponse()
        if response.status != 200:
            raise BackendError(_error_code(response))
        while line := response.readline(MAX_LINE_BYTES):
            if stop.cancelled:
                break
            yield line
    except (OSError, http.client.HTTPException) as exc:
        if stop.reason is None:
            raise BackendError(f"ENDPOINT_FAILURE:{type(exc).__name__}") from None
    finally:
        deadline.cancel()
        connection.close()
        if opened is not None:
            opened.close()  # the runtime stops generating when this connection goes away
    if stop.reason is not None:
        raise BackendError(stop.reason)


def post_json(url: str, body: Mapping[str, Any], *, timeout_seconds: float, cancel: CancelToken,
              credential: SecretValue | None = None) -> Any:
    """One JSON answer from ``url``, stoppable like ``post_lines``. None when the answer is not JSON."""
    parsed = urlsplit(url)
    lines = post_lines(urlunsplit((parsed.scheme, parsed.netloc, "", "", "")), parsed.path, body,
                       timeout_seconds=timeout_seconds, cancel=cancel, credential=credential, accept="application/json")
    try:
        return json.loads(b"".join(lines))
    except ValueError:
        return None
