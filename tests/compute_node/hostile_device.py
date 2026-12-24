"""A device that answers what it likes: bombs, drips, wrong forms. One raw socket server on loopback."""
from __future__ import annotations

import gzip
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

Reply = Callable[[socket.socket, bytes], None]


def whole(body: bytes, *headers: str, length: bool = True) -> Reply:
    lines = ["HTTP/1.1 200 OK", "content-type: application/json", *headers]
    if length:
        lines.append(f"content-length: {len(body)}")

    def reply(connection: socket.socket, _request: bytes) -> None:
        connection.sendall("\r\n".join(lines).encode() + b"\r\n\r\n" + body)

    return reply


def bomb(megabytes: int) -> Reply:
    return whole(gzip.compress(b"\0" * (megabytes * 1024 * 1024), 6), "content-encoding: gzip")


def endless(connection: socket.socket, _request: bytes) -> None:
    connection.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n")
    for _ in range(100_000):
        connection.sendall(b"x" * 65_536)


def drip(first: bytes) -> Reply:
    """``first`` and then one byte every 0.2 s: each single read is quick, the whole never ends."""
    def reply(connection: socket.socket, _request: bytes) -> None:
        connection.sendall(first)
        for _ in range(300):
            connection.sendall(b" ")
            time.sleep(0.2)

    return reply


@contextmanager
def answering(reply: Reply, seen: list[bytes] | None = None) -> Iterator[str]:
    listener = socket.create_server(("127.0.0.1", 0))

    def one(connection: socket.socket) -> None:
        with connection:
            try:
                request = connection.recv(65_536)
                if seen is not None:
                    seen.append(request)
                reply(connection, request)
            except OSError:
                pass  # the other side hung up, which is what these tests want

    def accept() -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=one, args=(connection,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        listener.close()
