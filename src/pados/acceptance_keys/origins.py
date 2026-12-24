# SPDX-License-Identifier: AGPL-3.0-only
"""Where a key of this computer may be used: ``http://localhost:<port>`` of the Control Center, nothing else.

WebAuthn accepts no IP address as a relying party, so the pages at ``http://127.0.0.1:<port>`` keep working but cannot
use a key. A browser asks ``[::1]`` first for ``localhost``: a foreign program that listens there on our port would be
served as the Control Center's own origin. ``pados.install.serve`` therefore takes that address as well, and nothing
here is given out while somebody else holds it.
"""
from __future__ import annotations

import errno
import socket
import sys
from typing import Final
from urllib.parse import urlsplit

from pados.config import Settings
from pados.remote.presence import WebAuthnPresenceVerifier

RP_ID: Final = "localhost"
_OURS: set[int] = set()


def own_origin(settings: Settings) -> str:
    return f"http://{RP_ID}" if settings.api_port == 80 else f"http://{RP_ID}:{settings.api_port}"


def key_origins(settings: Settings) -> tuple[str, ...]:
    """The Control Center's own address, and other ``localhost`` origins only when the owner configured them himself."""
    named = settings.identity_origins if "identity_allowed_origins" in settings.model_fields_set else ()
    return tuple(dict.fromkeys((own_origin(settings), *(item for item in named if urlsplit(item).hostname == RP_ID))))


def local_verifier(settings: Settings) -> WebAuthnPresenceVerifier:
    return WebAuthnPresenceVerifier(rp_id=RP_ID, origins=key_origins(settings))


def _listener(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        listener.bind(("::1", port))
        listener.listen(128)
    except BaseException:
        listener.close()
        raise
    return listener


def take_ipv6_loopback(port: int) -> socket.socket | None:
    """``[::1]:port`` for this server, or ``None``: no IPv6 on this computer, or another program is there."""
    try:
        listener = _listener(port)
    except OSError:
        return None
    _OURS.add(port)
    return listener


def localhost_is_ours(port: int) -> bool:
    if port in _OURS:
        return True
    try:
        _listener(port).close()
    except OSError as exc:
        return exc.errno not in {errno.EADDRINUSE, errno.EACCES}  # anything else: there is no IPv6 loopback to take
    return True
