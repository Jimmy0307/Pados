"""A stranger can occupy a bounded part of a device, and only for a short time."""
import socket
import ssl
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from device_support import PROJECT_A, Device, device_chat, home_settings, serving, set_up

from pados.compute_node import node_server
from pados.compute_node.chat_adapter import DeviceWork
from pados.compute_node.enrolment import add_device, authorize_device, available_models
from pados.compute_node.identity import sign_in_token
from pados.enterprise.classification import DataClassification


@pytest.fixture
def device(tmp_path: Path) -> Iterator[Device]:
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        yield running


def _plain(device: Device) -> socket.socket:
    return socket.create_connection(("127.0.0.1", device.config.port), timeout=10)


def _secure(device: Device) -> ssl.SSLSocket:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # a stranger does not check either
    return context.wrap_socket(_plain(device))


def _closed(connection: socket.socket, seconds: float) -> bool:
    connection.settimeout(seconds)
    try:
        while connection.recv(4096):
            pass
    except TimeoutError:
        return False
    except OSError:
        return True
    return True


def _until(done: Callable[[], bool]) -> None:
    end = time.monotonic() + 10
    while not done():
        assert time.monotonic() < end
        time.sleep(0.05)


def _answers(device: Device) -> bool:
    try:
        with closing(_secure(device)) as connection:
            connection.sendall(b"GET /health HTTP/1.1\r\nhost: x\r\nconnection: close\r\n\r\n")
            return connection.recv(100).startswith(b"HTTP/1.1 ")
    except OSError:
        return False


def test_one_address_holds_a_bounded_number_of_connections_also_before_tls(device: Device) -> None:
    held = [_plain(device) for _ in range(node_server.MAX_CONNECTIONS_PER_ADDRESS)]
    with closing(_plain(device)) as surplus:
        assert _closed(surplus, 3)
    assert not _answers(device)
    for one in held:
        one.close()
    _until(lambda: _answers(device))  # the places are free again


def test_all_addresses_together_are_bounded(device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(node_server, "MAX_CONNECTIONS", 2)
    held = [_plain(device) for _ in range(2)]
    with closing(_plain(device)) as surplus:
        assert _closed(surplus, 3)
    for one in held:
        one.close()


@pytest.mark.parametrize("sent", [b"", b"GET /health HTTP/1.1\r\nhost: x\r\nx-slow: ",
                                  b"POST /execute HTTP/1.1\r\nhost: x\r\ncontent-length: 100\r\n\r\n{"])
def test_a_request_that_does_not_arrive_is_ended(device: Device, monkeypatch: pytest.MonkeyPatch, sent: bytes) -> None:
    monkeypatch.setattr(node_server, "REQUEST_SECONDS", 0.5)
    with closing(_secure(device)) as connection:
        connection.sendall(sent)
        assert _closed(connection, 5)


def test_an_unfinished_handshake_is_ended(device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(node_server, "HANDSHAKE_SECONDS", 0.5)
    with closing(_plain(device)) as connection:
        assert _closed(connection, 5)


def test_a_registered_computer_works_beside_a_stranger(device: Device, tmp_path: Path) -> None:
    settings = home_settings(tmp_path)
    held = [_plain(device) for _ in range(node_server.MAX_CONNECTIONS_PER_ADDRESS - 6)]
    node, evidence = add_device(settings, device.code)
    authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence), evidence=evidence)
    work = DeviceWork("job", node.node_id, PROJECT_A, DataClassification.INTERNAL, 20)
    assert device_chat(settings, work).run("text")
    for one in held:
        one.close()


def _head(connection: ssl.SSLSocket) -> bytes:
    """One whole answer of a connection that stays open."""
    data = b""
    while b"\r\n\r\n" not in data:
        assert (one := connection.recv(1)), "the connection ended"
        data += one
    head, _, body = data.partition(b"\r\n\r\n")
    length = int(next(line for line in head.lower().split(b"\r\n") if line.startswith(b"content-length:")).split(b":")[1])
    while len(body) < length:
        assert (more := connection.recv(length - len(body))), "the connection ended"
        body += more
    return head


def _asked(device: Device) -> bytes:
    signed_in = f"Bearer {sign_in_token(device.code.credential)}"
    return f"GET /models HTTP/1.1\r\nhost: x\r\nauthorization: {signed_in}\r\n\r\n".encode()


def test_the_second_request_of_a_kept_connection_has_the_same_time_limit(device: Device,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(node_server, "REQUEST_SECONDS", 1.0)
    with closing(_secure(device)) as connection:
        connection.sendall(_asked(device))
        assert _head(connection).startswith(b"HTTP/1.1 200")
        connection.sendall(b"G")
        assert _closed(connection, 5)


def test_a_second_whole_request_may_take_longer_than_the_limit_to_answer(device: Device,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(node_server, "REQUEST_SECONDS", 0.5)
    models = device.runtime.models
    monkeypatch.setattr(device.runtime, "models", lambda: (time.sleep(1.2), models())[1])
    with closing(_secure(device)) as connection:
        connection.sendall(_asked(device) * 2)  # the second one waits here until the first is answered
        assert _head(connection).startswith(b"HTTP/1.1 200") and _head(connection).startswith(b"HTTP/1.1 200")


def test_a_stranger_does_not_keep_a_connection_with_single_bytes(device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(node_server, "REQUEST_SECONDS", 1.0)
    with closing(_secure(device)) as connection:
        connection.sendall(b"GET /health HTTP/1.1\r\nhost: x\r\n\r\n")
        assert _head(connection).startswith(b"HTTP/1.1 401")
        connection.sendall(b"G")
        assert _closed(connection, 5)
