# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a request really comes from this computer, for the loopback-only surfaces that ask for no credential.

The peer address alone is not enough: a web page whose own host name was pointed at 127.0.0.1 (DNS rebinding) also
arrives from there, but it cannot send a ``Host`` header that names this computer.
"""
from __future__ import annotations

from typing import Final

from fastapi import Request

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
