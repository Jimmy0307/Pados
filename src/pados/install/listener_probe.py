# SPDX-License-Identifier: AGPL-3.0-only
"""Whether the listener of the Remote console answers at its address. The remote package itself has no HTTP client."""
from __future__ import annotations

import socket

import httpx

_REFUSED_WITHOUT_SIGN_IN = frozenset({401, 429, 503})


def remote_console_answers(host: str, port: int) -> bool:
    """The Remote console refuses a request without a sign-in at this path, and nothing else does so."""
    name = f"[{host}]" if ":" in host else host
    try:
        with socket.create_connection((host, port), timeout=1.0):
            pass
        reply = httpx.get(f"http://{name}:{port}/remote/v1/health", timeout=3.0, trust_env=False,
                          headers={"X-Forwarded-Proto": "https"})  # what HttpsOnly wants; nothing secret is sent
    except (OSError, httpx.HTTPError):
        return False
    return reply.status_code in _REFUSED_WITHOUT_SIGN_IN
