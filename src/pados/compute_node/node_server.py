# SPDX-License-Identifier: AGPL-3.0-only
"""How a node listens: with its own certificate, and with a limit on what a stranger can occupy.

A stranger is refused before a request body is read, but a connection alone costs memory too, and an unfinished TLS
handshake the most. So every connection is counted the moment it arrives, before TLS, in all and per address, and one
that has not finished its handshake or sent a complete request in time is closed.
"""
from __future__ import annotations

import asyncio
import ssl
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import Any

from uvicorn.protocols.http.h11_impl import H11Protocol

from pados.compute_node.config import NodeConfig
from pados.identity import fs_security

MAX_CONNECTIONS = 64
MAX_CONNECTIONS_PER_ADDRESS = 16
HANDSHAKE_SECONDS = 10.0
REQUEST_SECONDS = 15.0
IDLE_SECONDS = 5


class _Places:
    """How many connections are open, by address."""

    def __init__(self) -> None:
        self._open: Counter[str] = Counter()

    def take(self, address: str) -> bool:
        if self._open.total() >= MAX_CONNECTIONS or self._open[address] >= MAX_CONNECTIONS_PER_ADDRESS:
            return False
        self._open[address] += 1
        return True

    def give_back(self, address: str) -> None:
        self._open[address] -= 1
        if self._open[address] <= 0:
            del self._open[address]


class _Requests(H11Protocol):
    """uvicorn's HTTP/1.1 with a time limit for each request to arrive completely."""

    def __init__(self, *args: Any, ended: Callable[[], None], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._ended = ended
        self._deadline: asyncio.TimerHandle | None = None

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        self._expect_request()

    def _expect_request(self) -> None:
        self._forget_deadline()
        self._deadline = self.loop.call_later(REQUEST_SECONDS, self.transport.abort)

    def _forget_deadline(self) -> None:
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None

    def data_received(self, data: bytes) -> None:
        super().data_received(data)
        self._forget_if_served()

    def _forget_if_served(self) -> None:
        # The limit ends with the last byte of the request, not with its first: a body may be dripped as well.
        # ``cycle`` stays the last request after its answer, so an answered one says nothing about the bytes that follow.
        if self.cycle is not None and not self.cycle.more_body and not self.cycle.response_complete:
            self._forget_deadline()

    def on_response_complete(self) -> None:
        self._expect_request()
        super().on_response_complete()
        self._forget_if_served()  # the next request may have arrived already, while the last one was answered

    def connection_lost(self, exc: Exception | None) -> None:
        self._forget_deadline()
        self._ended()
        super().connection_lost(exc)


class _Early(asyncio.Protocol):
    """Keeps what a caller sent together with the end of its handshake, before the handshake's result is read here."""

    def __init__(self) -> None:
        self.data = b""
        self.lost = False

    def data_received(self, data: bytes) -> None:
        self.data += data

    def connection_lost(self, exc: Exception | None) -> None:
        self.lost = True


class _Door(asyncio.Protocol):
    """Counts a new connection, then does the TLS handshake, then hands over to ``_Requests``."""

    def __init__(self, places: _Places, context: ssl.SSLContext | None, **uvicorn: Any) -> None:
        self._places = places
        self._context = context
        self._uvicorn = uvicorn
        self._opening: asyncio.Task[None] | None = None

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        address = str((transport.get_extra_info("peername") or ("unknown",))[0])
        if not self._places.take(address):
            transport.abort()
            return
        requests = _Requests(**self._uvicorn, ended=partial(self._places.give_back, address))
        if self._context is None:
            transport.set_protocol(requests)
            requests.connection_made(transport)
            return
        transport.pause_reading()  # until the handshake reads
        self._opening = asyncio.get_running_loop().create_task(self._handshake(transport, requests, self._context, address))

    async def _handshake(self, transport: asyncio.Transport, requests: _Requests, context: ssl.SSLContext,
                         address: str) -> None:
        early = _Early()
        try:
            secure = await asyncio.get_running_loop().start_tls(
                transport, early, context, server_side=True, ssl_handshake_timeout=HANDSHAKE_SECONDS)
        except (OSError, ConnectionError, asyncio.CancelledError):  # ssl.SSLError and TimeoutError are OSError
            secure = None
        if secure is None or early.lost:
            transport.abort()
            self._places.give_back(address)
            return
        secure.set_protocol(requests)
        requests.connection_made(secure)
        if early.data:
            requests.data_received(early.data)


def _tls(config: NodeConfig) -> ssl.SSLContext | None:
    """The node's certificate; a key that other accounts can read is refused."""
    if config.tls_certificate is None or config.tls_private_key is None:
        return None
    try:
        reason = fs_security.problem(config.tls_private_key)
    except fs_security.StoreInsecure:
        reason = "unreadable"
    if reason is not None:
        raise PermissionError("NODE_PRIVATE_KEY_NOT_PRIVATE")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(config.tls_certificate, config.tls_private_key)
    return context


def server_options(config: NodeConfig) -> dict[str, Any]:
    """What ``uvicorn`` needs. It listens for plain connections itself: TLS begins behind the door."""
    return {"http": partial(_Door, _Places(), _tls(config)), "ws": "none", "timeout_keep_alive": IDLE_SECONDS}
