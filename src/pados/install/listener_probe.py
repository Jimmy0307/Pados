# SPDX-License-Identifier: AGPL-3.0-only
"""Whether the listener of the Remote console answers at its address.

The remote package has no HTTP client of its own; this helper is its one named exception
(``tests/product/test_anti_clone_boundary.py``) and asks nothing but a loopback or private address of this installation.
"""
from __future__ import annotations

import socket

import httpx

from pados.remote.deployment import classify_bind_address

_REFUSED_WITHOUT_SIGN_IN = frozenset({401, 429, 503})


def remote_console_answers(host: str, port: int) -> bool:
    """The Remote console refuses a request without a sign-in at this path, and nothing else does so."""
    if classify_bind_address(host) not in {"LOOPBACK", "PRIVATE_OVERLAY"}:
        raise ValueError("PROBE_ADDRESS_NOT_PRIVATE")
    name = f"[{host}]" if ":" in host else host
    try:
        with socket.create_connection((host, port), timeout=1.0):
            pass
        reply = httpx.get(f"http://{name}:{port}/remote/v1/health", timeout=3.0, trust_env=False,
                          headers={"X-Forwarded-Proto": "https"})  # what HttpsOnly wants; nothing secret is sent
    except (OSError, httpx.HTTPError):
        return False
    return reply.status_code in _REFUSED_WITHOUT_SIGN_IN
