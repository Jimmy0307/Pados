# SPDX-License-Identifier: AGPL-3.0-only
"""Is this address a stand-in for a real service? A result against a stand-in is never called live.

Loopback addresses and the names reserved for tests and examples (RFC 2606, RFC 6761) are stand-ins. With ``resolve``
the name is looked up too, because a hosts file can point a real name at this computer.
"""
from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

LOOPBACK = "STAND_IN_LOOPBACK_ADDRESS"
RESERVED = "STAND_IN_RESERVED_NAME"
RESOLVED = "STAND_IN_RESOLVES_TO_LOOPBACK"
UNREADABLE = "STAND_IN_ADDRESS_UNREADABLE"
_RESERVED_ENDINGS = ("test", "example", "invalid", "example.com", "example.net", "example.org")

Resolver = Callable[[str], tuple[str, ...]]


def addresses(host: str) -> tuple[str, ...]:
    return tuple(str(row[4][0]) for row in socket.getaddrinfo(host, None))


def _is_this_computer(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    mapped = parsed.ipv4_mapped if isinstance(parsed, ipaddress.IPv6Address) else None
    actual = mapped or parsed
    return actual.is_loopback or actual.is_unspecified


def stand_in(url: str, *, resolve: Resolver | None = None) -> str | None:
    """The closed code that makes ``url`` a stand-in, or ``None``. An address that cannot be read counts as one."""
    try:
        host = (urlsplit(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return UNREADABLE
    if not host:
        return UNREADABLE
    if host == "localhost" or host.endswith(".localhost") or _is_this_computer(host):
        return LOOPBACK
    if any(host == ending or host.endswith(f".{ending}") for ending in _RESERVED_ENDINGS):
        return RESERVED
    if resolve is not None:
        try:
            found = resolve(host)
        except (OSError, UnicodeError):
            return None  # not reachable at all: the check that calls it says so
        if any(_is_this_computer(address) for address in found):
            return RESOLVED
    return None
