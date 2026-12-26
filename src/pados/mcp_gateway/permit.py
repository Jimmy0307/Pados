# SPDX-License-Identifier: AGPL-3.0-only
"""The last question before the arguments of an approved call leave: may this still happen?

The contained worker holds the conversation, but only PADOS can read the approval. So the worker asks, right before it sends
``tools/call``, over a loopback connection that exists for this one call. It proves with a key from its own input that it is
the worker; the server it talks to never gets that key. No answer, a broken answer and a check that fails are all a no.

Standard library only, because the contained worker loads it as well.
"""
from __future__ import annotations

import re
import secrets
import socket
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from pados.capability_loop.mcp_stdio import McpError
from pados.mcp_gateway.session import Clock

UNAVAILABLE = "MCP_PERMIT_UNAVAILABLE"
_YES = b"YES"
_CODE = re.compile(r"MCP_[A-Z_]{1,80}")
_ANSWER_BYTES = 100
_KEY_BYTES = 64  # as sent: hexadecimal
_STRANGER_SECONDS = 1.0  # for a connection that does not say who it is
_POLL_SECONDS = 0.1


def _received(connection: socket.socket, most: int) -> bytes:
    data = b""
    while len(data) < most and (part := connection.recv(most - len(data))):
        data += part
    return data


class Permit:
    """PADOS's side. ``allowed`` raises when the call may not happen any more; its closed code goes to the worker."""

    def __init__(self, allowed: Callable[[], None]) -> None:
        self._allowed, self._key = allowed, secrets.token_hex(_KEY_BYTES // 2)
        self._over = threading.Event()
        self._door = socket.create_server(("127.0.0.1", 0))
        self._door.settimeout(_POLL_SECONDS)
        self.address: dict[str, Any] = {"port": self._door.getsockname()[1], "key": self._key}
        self._thread = threading.Thread(target=self._serve, daemon=True, name="pados-mcp-permit")

    def __enter__(self) -> Permit:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._over.set()
        self._thread.join(5)
        self._door.close()

    def _serve(self) -> None:
        while not self._over.is_set():
            try:
                connection, _ = self._door.accept()
            except TimeoutError:
                continue
            except OSError:
                return  # nobody can ask any more, which is a no
            with connection:
                try:
                    connection.settimeout(_STRANGER_SECONDS)
                    if secrets.compare_digest(_received(connection, _KEY_BYTES), self._key.encode("ascii")):
                        connection.sendall(self._answer())
                except OSError:
                    continue

    def _answer(self) -> bytes:
        try:
            self._allowed()
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, the call does not happen
            code = getattr(exc, "code", None)
            return (code if isinstance(code, str) and _CODE.fullmatch(code) else UNAVAILABLE).encode("ascii")
        return _YES


def _asked(address: Mapping[str, Any], clock: Clock) -> bytes:
    """What PADOS said; empty when it closed the connection first, as it does with one that is slow to say who it is."""
    with socket.create_connection(("127.0.0.1", int(address["port"])), timeout=clock.left()) as connection:
        try:
            connection.sendall(str(address["key"]).encode("ascii"))
            connection.settimeout(clock.left())
            return _received(connection, _ANSWER_BYTES)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            return b""


def ask_permit(address: Mapping[str, Any], clock: Clock) -> None:
    """The worker's side. Returns only after a yes. On a busy computer it may have to ask more than once."""
    try:
        while not (answer := _asked(address, clock)):
            time.sleep(min(_POLL_SECONDS, clock.left()))
    except TimeoutError:
        raise McpError("MCP_TIMEOUT") from None
    except OSError:
        raise McpError(UNAVAILABLE) from None
    if answer != _YES:
        code = answer.decode("ascii", "replace")
        raise McpError(code if _CODE.fullmatch(code) else UNAVAILABLE)
