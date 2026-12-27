# SPDX-License-Identifier: AGPL-3.0-only
"""Whether an address belongs to the public internet. One rule for everything that may go there and nowhere else."""
from __future__ import annotations

import ipaddress

# Addresses that carry another one, or once did. ``ipaddress`` calls some of them global, and a translator on the way
# would turn them into an address inside this network: IPv4-compatible, local NAT64, Teredo, 6to4 and its relays, site-local.
_CARRIERS = tuple(ipaddress.ip_network(item) for item in (
    "::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16", "fec0::/10", "192.88.99.0/24"))
# In a network with IPv6 only, the name server answers for a public IPv4 server with this prefix and the address in the
# last 32 bits (RFC 6052). The translator goes to exactly that address, so that address is judged.
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_ASSIGNED = ipaddress.IPv6Network("2000::/3")  # every other public IPv6 address is in here


def is_public_address(address: str) -> bool:
    """Raises ``ValueError`` for what is not an address."""
    found = ipaddress.ip_address(address)
    if isinstance(found, ipaddress.IPv6Address) and found.ipv4_mapped is not None:
        found = found.ipv4_mapped
    elif found in _NAT64:
        found = ipaddress.IPv4Address(int(found) & 0xFFFFFFFF)
    elif isinstance(found, ipaddress.IPv6Address) and found not in _ASSIGNED:
        return False
    return found.is_global and not found.is_multicast and not any(found in item for item in _CARRIERS)
