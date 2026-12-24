# SPDX-License-Identifier: AGPL-3.0-only
"""The limits on what a device may answer: how much, how long, and in which form.

A registered device can still be broken or hostile. So every answer is asked for uncompressed and refused when it is
not, read in pieces up to a fixed size, and ended at one time limit for the whole exchange. The limit of ``httpx``
alone is per read, so a device that sends one byte every two seconds could hold the caller for ever.
"""
from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Mapping
from typing import Any

import httpx

MAX_ANSWER_BYTES = 1024 * 1024  # a description, a job record, an error
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
ARTIFACT_PATH = "/artifacts/"
DEFAULT_SECONDS = 5.0


class AnswerRefused(httpx.TransportError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Watchdog:
    """Shuts the connection at the end of the time, whatever the reading thread waits for at that moment."""

    def __init__(self, seconds: float) -> None:
        self.end = time.monotonic() + seconds
        self.fired = threading.Event()
        self._sockets: list[socket.socket] = []
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True

    def trace(self, event: str, info: Mapping[str, Any]) -> None:
        """``httpx``'s trace hook: names each stream as it is opened."""
        if event not in {"connection.connect_tcp.complete", "connection.start_tls.complete"}:
            return
        found = info["return_value"].get_extra_info("socket")
        if isinstance(found, socket.socket):
            self._sockets.append(found)
        if self.fired.is_set():
            self._fire()

    def _fire(self) -> None:
        self.fired.set()
        for one in list(self._sockets):
            with contextlib.suppress(OSError):
                socket.socket.shutdown(one, socket.SHUT_RDWR)

    def __enter__(self) -> _Watchdog:
        self._timer.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._timer.cancel()


class BoundedTransport(httpx.BaseTransport):
    """One connection per request: the watchdog then always holds the socket it has to end."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        timeout = request.extensions.get("timeout") or {}
        seconds = float(timeout.get("read") or DEFAULT_SECONDS)
        limit = MAX_ARTIFACT_BYTES if request.url.path.startswith(ARTIFACT_PATH) else MAX_ANSWER_BYTES
        request.headers["accept-encoding"] = "identity"
        request.headers["connection"] = "close"
        with _Watchdog(seconds) as watchdog:
            request.extensions = {**request.extensions, "trace": watchdog.trace}
            try:
                response = self._inner.handle_request(request)
                try:
                    body = _read(response, limit, watchdog)
                finally:
                    response.close()
            except AnswerRefused:
                raise
            except httpx.TransportError:
                if watchdog.fired.is_set():
                    raise httpx.ReadTimeout("NODE_TIMEOUT", request=request) from None
                raise
        return httpx.Response(response.status_code, headers=_kept(response.headers), content=body, request=request)

    def close(self) -> None:
        self._inner.close()


def _kept(headers: httpx.Headers) -> list[tuple[str, str]]:
    return [(name, value) for name, value in headers.multi_items()
            if name.lower() not in {"transfer-encoding", "content-length"}]


def _read(response: httpx.Response, limit: int, watchdog: _Watchdog) -> bytes:
    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise AnswerRefused("NODE_ANSWER_ENCODING_REFUSED")
    stated = response.headers.get("content-length", "0")
    if stated.isdecimal() and int(stated) > limit:
        raise AnswerRefused("NODE_ANSWER_TOO_LARGE")
    pieces: list[bytes] = []
    size = 0
    assert isinstance(response.stream, httpx.SyncByteStream)
    for piece in response.stream:
        size += len(piece)
        if size > limit:
            raise AnswerRefused("NODE_ANSWER_TOO_LARGE")
        if time.monotonic() > watchdog.end:
            raise httpx.ReadTimeout("NODE_TIMEOUT")
        pieces.append(piece)
    return b"".join(pieces)
