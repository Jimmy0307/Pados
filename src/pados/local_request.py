# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a request really comes from this computer, for the loopback-only surfaces.

The peer address alone is not enough: a web page whose own host name was pointed at 127.0.0.1 (DNS rebinding) also
arrives from there, but it cannot send a ``Host`` header that names this computer. ``LoopbackHostGuard`` applies the
same rule to the whole API before any route runs. Neither is a credential: the routes ask for one themselves.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Final
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_LOOPBACK_PEERS: Final = frozenset({"127.0.0.1", "::1", "localhost"})
_LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "[::1]"})
_TEST_PEER, _TEST_HOST = "testclient", "testserver"  # Starlette's in-process client; a socket never has this peer


def _host_name(header: str) -> str:
    value = header.strip().lower()
    if value.startswith("["):
        return value[:value.find("]") + 1]
    return value.partition(":")[0]


def is_local_request(request: Request) -> bool:
    peer = request.client.host if request.client else ""
    host = _host_name(request.headers.get("host", ""))
    if peer == _TEST_PEER:
        return host == _TEST_HOST or host in _LOOPBACK_HOSTS
    return peer in _LOOPBACK_PEERS and host in _LOOPBACK_HOSTS


HOST_NOT_ALLOWED: Final = "HOST_NOT_ALLOWED"
# Served to an overlay name as well; every one of its routes signs the caller in (pados.remote.auth).
_OWN_HOST_RULES: Final = ("/remote/v1/",)


class LoopbackHostGuard:
    """Refuse a request whose ``Host`` names neither this computer nor an origin the owner configured."""

    def __init__(self, app: ASGIApp, *, origins: Iterable[str] = ()) -> None:
        self._app = app
        self._allowed = _LOOPBACK_HOSTS | {_host_name(urlsplit(origin).netloc) for origin in origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or str(scope.get("path", "")).startswith(_OWN_HOST_RULES):
            await self._app(scope, receive, send)
            return
        if scope["type"] == "http" and self._accepts(scope):
            await self._app(scope, receive, send)
        elif scope["type"] == "http":
            await JSONResponse({"detail": HOST_NOT_ALLOWED}, status_code=403)(scope, receive, send)
        else:  # the API has no websocket; none may be added without a decision here
            await send({"type": "websocket.close", "code": 1008})

    def _accepts(self, scope: Scope) -> bool:
        hosts = [value.decode("latin-1") for name, value in scope["headers"] if name == b"host"]
        if len(hosts) != 1:
            return False
        peer = (scope.get("client") or ("",))[0]
        host = _host_name(hosts[0])
        return host in self._allowed or (peer == _TEST_PEER and host == _TEST_HOST)
