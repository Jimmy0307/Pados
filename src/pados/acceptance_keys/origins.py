# SPDX-License-Identifier: AGPL-3.0-only
"""Where a key of this computer may be used: ``http://localhost:<port>`` of the Control Center, nothing else.

WebAuthn accepts no IP address as a relying party, so the pages at ``http://127.0.0.1:<port>`` keep working but cannot
use a key. A browser asks ``[::1]`` first for ``localhost``: a foreign program that listens there on our port would be
served as the Control Center's own origin. ``pados.install.serve`` therefore takes that address as well, and nothing
here is given out while somebody else holds it. Whose name it is, is decided once for the life of the process: a page
that a foreign program served may still be open after that program ended.
"""
from __future__ import annotations

import errno
import socket
import sys
import threading
from typing import Final
from urllib.parse import urlsplit

from pados.config import Settings
from pados.remote.presence import WebAuthnPresenceVerifier

RP_ID: Final = "localhost"
_OURS: dict[int, bool] = {}  # decided once for each port
_KEPT: list[socket.socket] = []  # bound, never listening: a browser goes on to 127.0.0.1
_LOCK = threading.Lock()


def own_origin(settings: Settings) -> str:
    return f"http://{RP_ID}" if settings.api_port == 80 else f"http://{RP_ID}:{settings.api_port}"


def key_origins(settings: Settings) -> tuple[str, ...]:
    """The Control Center's own address, and other ``localhost`` origins only when the owner configured them himself."""
    named = settings.identity_origins if "identity_allowed_origins" in settings.model_fields_set else ()
    return tuple(dict.fromkeys((own_origin(settings), *(item for item in named if urlsplit(item).hostname == RP_ID))))


def local_verifier(settings: Settings) -> WebAuthnPresenceVerifier:
    return WebAuthnPresenceVerifier(rp_id=RP_ID, origins=key_origins(settings))


def _bound(port: int, *, serving: bool) -> socket.socket:
    listener = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif serving:  # a socket that does not listen would share the address with this option
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        listener.bind(("::1", port))
        if serving:
            listener.listen(128)
    except BaseException:
        listener.close()
        raise
    return listener


def _decided(port: int, *, serving: bool) -> socket.socket | None:
    try:
        listener = _bound(port, serving=serving)
    except OSError as exc:
        # Taken by another program, or there is no IPv6 loopback on this computer that anybody could take.
        _OURS[port] = exc.errno not in {errno.EADDRINUSE, errno.EACCES}
        return None
    _OURS[port] = True
    return listener


def take_ipv6_loopback(port: int) -> socket.socket | None:
    """``[::1]:port`` for a server that starts now, or ``None``: no IPv6 on this computer, or another program is there."""
    with _LOCK:
        return _decided(port, serving=True)


def localhost_is_ours(port: int) -> bool:
    """As decided at the start; a server that was started without ``take_ipv6_loopback`` decides at the first question."""
    with _LOCK:
        if port not in _OURS:
            kept = _decided(port, serving=False)
            if kept is not None:
                _KEPT.append(kept)
        return _OURS[port]
