# SPDX-License-Identifier: AGPL-3.0-only
"""A contract for a public API reaches public addresses only, judged when the connection is made. No name is really
looked up and no public address is contacted here."""
from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from pados.compute_node import public_transport
from pados.compute_node.circuit import CircuitState, reset_circuits
from pados.compute_node.gateway import GatewayBackend, GatewayError, GatewayFailure
from pados.compute_node.gateway_contract import GatewayContract, parse_gateway_contract
from pados.compute_node.public_transport import PublicOnlyTransport
from pados.connectivity.public_address import is_public_address
from pados.runtime_plane.plan import gateway_model_ref
from tests.compute_node.gateway_support import KEY_ENV, running_sim, self_signed_certificate, sim_contract, sim_key

PUBLIC, OTHER = "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(KEY_ENV, sim_key())
    reset_circuits()
    yield
    reset_circuits()


def resolves(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    def look_up(host: str, port: int, *_: Any, **__: Any) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (item, port)) for item in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", look_up)


@pytest.mark.parametrize(("address", "public"), [
    (PUBLIC, True), (OTHER, True), ("10.0.0.5", False), ("192.168.1.10", False), ("172.16.0.1", False), ("127.0.0.1", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("198.18.0.5", False), ("0.0.0.0", False), ("224.0.0.1", False),
    ("::1", False), ("fd00::1", False), ("fe80::1%3", False), ("::ffff:192.168.1.10", False), ("64:ff9b::c0a8:10a", False),
    ("64:ff9b::5db8:d822", True), ("64:ff9b::7f00:1", False), ("64:ff9b::a00:5", False), ("64:ff9b::a9fe:a9fe", False),
    ("64:ff9b::6440:1", False), ("64:ff9b::c058:6301", False), ("64:ff9b::", False), ("64:ff9b:1::5db8:d822", False),
    ("64:ff9b:0:0:1::5db8:d822", False),
    ("2002:c0a8:10a::1", False)])
def test_which_addresses_are_public(address: str, public: bool) -> None:
    assert is_public_address(address) is public


@pytest.mark.parametrize("addresses", [("192.168.1.10",), (PUBLIC, "10.0.0.5"), ("::1",)])
def test_a_name_that_leads_to_a_private_address_gets_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                             addresses: tuple[str, ...]) -> None:
    resolves(monkeypatch, *addresses)

    def connected(*_: Any, **__: Any) -> httpx.Response:
        raise AssertionError("a connection was made")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", connected)
    gateway = GatewayBackend("gw", contract=parse_gateway_contract(sim_contract("https://api.example", public_only=True)),
                             sleep=lambda _: None)
    for _ in range(4):
        with pytest.raises(GatewayError) as caught:
            gateway.check_health()
        assert caught.value.failure is GatewayFailure.ADDRESS_NOT_PUBLIC
    assert gateway.circuit.state is CircuitState.CLOSED  # it is a refusal here, not a fault of the server
    assert len(gateway.recorder.recent()) == 4  # and is not tried again


def test_the_connection_goes_to_the_address_that_was_checked() -> None:
    seen: list[tuple[str, str, str]] = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers["host"], str(request.extensions["sni_hostname"])))
        if len(seen) == 1:
            raise httpx.ConnectError("synthetic", request=request)
        return httpx.Response(200)

    def look_up(host: str, port: int, *_: Any, **__: Any) -> list[tuple[Any, ...]]:
        return [(0, 0, 0, "", (item, port)) for item in (OTHER, PUBLIC, PUBLIC)]

    with httpx.Client(transport=PublicOnlyTransport(httpx.MockTransport(reply), look_up=look_up)) as client:
        assert client.post("https://api.example/v1/x", json={}).status_code == 200
    assert seen == [(OTHER, "api.example", "api.example"), (PUBLIC, "api.example", "api.example")]


def test_a_name_that_is_not_found_is_still_a_name_that_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_: Any, **__: Any) -> Any:
        raise socket.gaierror(11001, "getaddrinfo failed")

    monkeypatch.setattr(socket, "getaddrinfo", missing)
    gateway = GatewayBackend("gw", contract=parse_gateway_contract(sim_contract("https://api.example", public_only=True)),
                             sleep=lambda _: None)
    with pytest.raises(GatewayError) as caught:
        gateway.check_health()
    assert caught.value.failure is GatewayFailure.DNS_FAILED


@pytest.mark.parametrize("names", ["DNS:api.example", "IP:127.0.0.1"])
def test_the_certificate_must_name_the_host_and_not_the_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                                names: str) -> None:
    pair = self_signed_certificate(tmp_path, names)
    if pair is None:
        pytest.skip("openssl is not available to make a test-only certificate")
    resolves(monkeypatch, "127.0.0.1")
    monkeypatch.setattr(public_transport, "is_public_address", lambda _: True)  # only to reach the simulator
    with running_sim(None, cert=str(pair[0]), key_file=str(pair[1])) as port:
        gateway = GatewayBackend("gw", sleep=lambda _: None, contract=parse_gateway_contract(
            sim_contract(f"https://api.example:{port}", public_only=True, tls_ca_file=str(pair[0]))))
        if names.startswith("DNS"):
            assert gateway.check_health() == 200
        else:
            with pytest.raises(GatewayError) as caught:
                gateway.check_health()
            assert caught.value.failure is GatewayFailure.TLS_FAILED


def test_a_contract_written_by_hand_still_reaches_a_server_in_the_house() -> None:
    contract = parse_gateway_contract(sim_contract("https://192.168.1.10"))
    gateway = GatewayBackend("gw", contract=contract)
    with gateway._client_factory(httpx.Timeout(1)) as client:
        assert not isinstance(client._transport, PublicOnlyTransport)


def test_contracts_from_before_keep_their_authorization() -> None:
    contract = parse_gateway_contract(sim_contract("https://gateway.example"))
    dumped = contract.model_dump(mode="json")
    assert "public_only" not in dumped
    public = contract.model_copy(update={"public_only": True})
    assert GatewayContract.model_validate(public.model_dump(mode="json")).public_only is True
    assert gateway_model_ref("gw", "m", contract) != gateway_model_ref("gw", "m", public)
