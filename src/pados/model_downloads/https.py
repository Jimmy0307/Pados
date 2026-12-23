# SPDX-License-Identifier: AGPL-3.0-only
"""Reading from an https address on the internet that a person named.

Every address on the way, also after a redirect, must be https on port 443 and resolve only to public addresses; the
connection goes to the address that was checked, so a name can not point somewhere else a moment later. No credential,
cookie or proxy setting is used.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

AGENT = "pados-model-download"
MAX_REDIRECTS, CONNECT_SECONDS, READ_SECONDS = 5, 10.0, 60.0
_REDIRECT = frozenset({301, 302, 303, 307, 308})


class DownloadRefused(Exception):  # noqa: N818 - a refusal, not an internal error
    """``code`` is closed and carries nothing of the answer."""

    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code, self.status = code, status


Connector = Callable[[str], http.client.HTTPConnection]


# Addresses that carry another one, or once did. ``ipaddress`` calls some of them global, and a translator on the way
# would turn them into an address inside this network: IPv4-compatible, NAT64, Teredo, 6to4 and its relays, site-local.
_CARRIERS = tuple(ipaddress.ip_network(item) for item in (
    "::/96", "64:ff9b::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16", "fec0::/10", "192.88.99.0/24"))


def _public(address: str) -> bool:
    found = ipaddress.ip_address(address)
    if isinstance(found, ipaddress.IPv6Address) and found.ipv4_mapped is not None:
        found = found.ipv4_mapped
    return found.is_global and not found.is_multicast and not any(found in item for item in _CARRIERS)


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str) -> None:
        self._tls, self._address = ssl.create_default_context(), address
        super().__init__(host, 443, timeout=CONNECT_SECONDS, context=self._tls)

    def connect(self) -> None:
        raw = socket.create_connection((self._address, 443), CONNECT_SECONDS)
        raw.settimeout(READ_SECONDS)
        self.sock = self._tls.wrap_socket(raw, server_hostname=self.host)


def connect_public(host: str) -> http.client.HTTPConnection:
    try:
        addresses = [str(item[4][0]) for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        raise DownloadRefused("DOWNLOAD_ADDRESS_NOT_FOUND", 502) from None
    if not addresses or not all(_public(item) for item in addresses):
        raise DownloadRefused("DOWNLOAD_ADDRESS_NOT_PUBLIC", 422)
    return _Pinned(host, addresses[0])


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]
    read: Callable[[int], bytes]


def split_https(url: str) -> tuple[str, str]:
    """Host and request target of an acceptable address."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise DownloadRefused("DOWNLOAD_URL_INVALID", 422) from None
    if parsed.scheme != "https" or not parsed.hostname or port not in (None, 443) or parsed.username is not None \
            or parsed.password is not None or any(ord(char) <= 32 or ord(char) > 126 or char == "\\" for char in url):
        raise DownloadRefused("DOWNLOAD_URL_INVALID", 422)
    return parsed.hostname, (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")


@contextmanager
def _network() -> Iterator[None]:
    try:
        yield
    except (OSError, http.client.HTTPException):
        raise DownloadRefused("DOWNLOAD_SERVER_UNREACHABLE", 502) from None


def _reader(response: http.client.HTTPResponse) -> Callable[[int], bytes]:
    def read(size: int) -> bytes:
        with _network():
            return response.read(size)

    return read


def _next(url: str, location: str) -> str:
    try:
        return urljoin(url, location)
    except ValueError:
        raise DownloadRefused("DOWNLOAD_URL_INVALID", 422) from None


@contextmanager
def opened(url: str, *, connect: Connector = connect_public, headers: Mapping[str, str] | None = None,
           body: bytes | None = None) -> Iterator[Answer]:
    """The answer after at most ``MAX_REDIRECTS`` redirects. Its body is read by the caller, as far as it wants.

    Only the network counts as an unreachable server; an error of the caller, such as a full disk, stays its own."""
    for _ in range(MAX_REDIRECTS + 1):
        host, target = split_https(url)
        connection = connect(host)
        try:
            with _network():
                connection.request("GET" if body is None else "POST", target, body=body, headers={
                    "Host": host, "User-Agent": AGENT, "Accept-Encoding": "identity", "Connection": "close",
                    **(headers or {})})
                response = connection.getresponse()
            if response.status in _REDIRECT:
                url = _next(url, response.getheader("Location") or "")
                continue
            yield Answer(response.status, {key.lower(): value for key, value in response.getheaders()}, _reader(response))
            return
        finally:
            connection.close()
    raise DownloadRefused("DOWNLOAD_TOO_MANY_REDIRECTS", 502)


def read_small(url: str, limit: int, *, connect: Connector = connect_public, headers: Mapping[str, str] | None = None,
               body: bytes | None = None) -> bytes:
    with opened(url, connect=connect, headers=headers, body=body) as answer:
        if answer.status in (401, 403, 404):  # publishers answer a private or missing model in any of these ways
            raise DownloadRefused("MODEL_NOT_FOUND_AT_PUBLISHER", 404)
        if answer.status != 200:
            raise DownloadRefused("DOWNLOAD_SERVER_REFUSED", 502)
        data = answer.read(limit + 1)
    if len(data) > limit:
        raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502)
    return data


def parse_json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise DownloadRefused("PUBLISHER_ANSWER_INVALID", 502) from None
