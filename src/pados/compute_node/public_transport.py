# SPDX-License-Identifier: AGPL-3.0-only
"""An HTTP transport that reaches public addresses only.

The name is looked up when the connection is made, every address it has must be public, and the connection goes to an
address that was checked. So a name cannot point into this network, nor point somewhere else a moment later. The server
still has to prove with its certificate that it is the host that was named.
"""
from __future__ import annotations

import socket
from collections.abc import Callable
from typing import Any

import httpx

from pados.connectivity.public_address import is_public_address

ADDRESSES_TRIED = 3
LookUp = Callable[..., list[tuple[Any, ...]]]


class AddressNotPublic(httpx.ConnectError):
    """The name leads into a private network, or to this computer. Nothing was sent."""


class PublicOnlyTransport(httpx.BaseTransport):
    """``look_up`` exists for tests; it is ``socket.getaddrinfo``."""

    def __init__(self, inner: httpx.BaseTransport, *, look_up: LookUp | None = None) -> None:
        self._inner, self._look_up = inner, look_up

    def _addresses(self, request: httpx.Request) -> list[str]:
        look_up: LookUp = self._look_up or socket.getaddrinfo
        try:
            rows = look_up(request.url.host, request.url.port or 443, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as exc:
            raise httpx.ConnectError(f"getaddrinfo: {type(exc).__name__}", request=request) from exc
        found = list(dict.fromkeys(str(row[4][0]) for row in rows))
        if not found or not all(is_public_address(item) for item in found):
            raise AddressNotPublic("ADDRESS_NOT_PUBLIC", request=request)
        return found[:ADDRESSES_TRIED]

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host, failure = request.url.host, None
        for address in self._addresses(request):
            pinned = httpx.Request(request.method, request.url.copy_with(host=address), headers=request.headers,
                                   stream=request.stream, extensions={**request.extensions, "sni_hostname": host})
            try:
                return self._inner.handle_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:  # nothing was sent yet
                failure = exc
        assert failure is not None  # there is at least one address
        raise failure

    def close(self) -> None:
        self._inner.close()
