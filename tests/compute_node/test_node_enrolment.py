"""Adding a second computer: join code, pinned certificate, a person's authorization, and taking it back."""
import base64
import json
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from device_support import NOW, PROJECT_A, PROJECT_B, Device, free_port, home_settings, serving, set_up
from pydantic import ValidationError
from typer.testing import CliRunner

from pados.cli import node as command
from pados.compute_node.config import is_private_host, private_http_url, validate_bind
from pados.compute_node.credentials import NodeCredentialStore, NodeSecretResolver
from pados.compute_node.device_registry import DeviceError, change_registry, load_registry, registry_path, with_node
from pados.compute_node.enrolment import (
    add_device,
    authorize_device,
    available_models,
    check_device,
    remove_device,
    revoke_device,
)
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.node_setup import TEST_SERVER, NodePlan, decode_join_code, init_node, join_code
from pados.compute_node.provider import LocalInferenceProvider, RouteIntent, RoutingDenied
from pados.compute_node.registry import NodeClient, NodeClientError, NodeProber, NodeRegistration
from pados.compute_node.transport import TransportRefused, create_certificate, fetch_certificate, node_http
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.identity import fs_security, person

CLI = CliRunner()


@pytest.fixture
def device(tmp_path: Path) -> Iterator[Device]:
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        yield running


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    built = home_settings(tmp_path)
    monkeypatch.setattr(command, "get_settings", lambda: built)
    return built


def _person(monkeypatch: pytest.MonkeyPatch, typed: str) -> None:
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda prompt: typed)
    monkeypatch.setattr(person, "_account", lambda: "someone")


# -- the way of the owner ---------------------------------------------------------------------------------------

def test_add_authorize_use_revoke_remove(device: Device, settings: Settings) -> None:
    node, evidence = add_device(settings, decode_join_code(device.code.encode()))
    assert evidence["identity_verified"] and evidence["state"] == "UNAUTHORIZED"
    assert evidence["reasons"][0] == "NODE_NOT_AUTHORIZED"
    models = available_models(evidence)
    registry = load_registry(registry_path(settings))
    intent = RouteIntent(NodeCapability.LOCAL_INFERENCE, DataClassification.INTERNAL, PROJECT_A)
    with pytest.raises(RoutingDenied):
        LocalInferenceProvider(registry).route(intent)

    allowed = authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=models, evidence=evidence)
    assert allowed.max_classification is DataClassification.INTERNAL
    provider = LocalInferenceProvider(load_registry(registry_path(settings)))
    route = provider.route(intent)
    done = provider.execute(route, run_id="r", work_package_id="w", inputs=[{"messages": [
        {"role": "user", "content": "hello"}]}], output_path="a.txt", allowed_paths=("a.txt",), timeout_seconds=10)
    assert done.artifact_bytes and done.receipt["node_id"] == node.node_id
    for refused in (RouteIntent(intent.capability, DataClassification.CONFIDENTIAL, PROJECT_A),
                    RouteIntent(intent.capability, DataClassification.INTERNAL, PROJECT_B)):
        with pytest.raises(RoutingDenied):
            provider.route(refused)

    revoke_device(settings, node.node_id)
    with pytest.raises(RoutingDenied):
        LocalInferenceProvider(load_registry(registry_path(settings))).route(intent)
    remove_device(settings, node.node_id)
    after = load_registry(registry_path(settings))
    assert not after.nodes and NodeCredentialStore(after.state_dir).read(node.node_id) is None


def test_the_commands_do_the_same_and_only_a_person_authorizes(device: Device, settings: Settings, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    node_id = device.code.node_id
    added = CLI.invoke(command.node_app, ["add", "--code-file", "-"], input=device.code.encode())
    assert added.exit_code == 0, added.output
    assert device.code.credential not in added.output
    refused = CLI.invoke(command.node_app, ["authorize", node_id, "--project", PROJECT_A])
    assert refused.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in refused.output
    _person(monkeypatch, "wrong")
    assert CLI.invoke(command.node_app, ["authorize", node_id, "--project", PROJECT_A]).exit_code == 1
    assert not load_registry(registry_path(settings)).get(node_id).authorized
    _person(monkeypatch, node_id[4:12])
    done = CLI.invoke(command.node_app, ["authorize", node_id, "--project", PROJECT_A])
    assert done.exit_code == 0, done.output
    listed = json.loads(CLI.invoke(command.node_app, ["list"]).stdout)["devices"][0]
    assert listed["authorized"] is True and listed["projects"] == [PROJECT_A] and listed["last_seen"]
    assert listed["certificate"] == "PINNED"
    assert CLI.invoke(command.node_app, ["revoke", node_id]).exit_code == 0
    assert CLI.invoke(command.node_app, ["remove", node_id]).exit_code == 0
    assert "DEVICE_NOT_REGISTERED" in CLI.invoke(command.node_app, ["remove", node_id]).output


def test_authorizing_needs_named_projects_and_offered_models(device: Device, settings: Settings) -> None:
    node, evidence = add_device(settings, device.code)
    models = available_models(evidence)
    for projects, chosen, code in (((), models, "PROJECT_ID_REQUIRED"), (("*",), models, "PROJECT_ID_REQUIRED"),
                                   ((PROJECT_A,), ("ollama/other@1",), "MODEL_NOT_OFFERED_BY_DEVICE")):
        with pytest.raises(DeviceError, match=code):
            authorize_device(settings, node.node_id, projects=projects, models=chosen, evidence=evidence)
    unproven = {**evidence, "identity_verified": False}
    with pytest.raises(DeviceError, match="DEVICE_NOT_VERIFIED"):
        authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=models, evidence=unproven)


# -- transport --------------------------------------------------------------------------------------------------

def test_another_certificate_at_the_address_is_refused_before_the_credential(device: Device, settings: Settings,
                                                                            tmp_path: Path) -> None:
    node, _ = add_device(settings, device.code)
    (tmp_path / "other").mkdir()
    other = create_certificate(tmp_path / "other", hosts=("127.0.0.1",))
    swapped = node.model_copy(update={"tls_certificate": other.certificate.read_text(encoding="ascii")})
    registry = load_registry(registry_path(settings))
    evidence = NodeProber(registry).probe(swapped)
    assert evidence["reasons"] == ["NODE_CERTIFICATE_MISMATCH"] and not evidence["reachable"]
    client = NodeClient(swapped, "x" * 40)
    with pytest.raises(NodeClientError, match="NODE_CERTIFICATE_MISMATCH"):
        client.verified("/capabilities")
    client.close()
    with pytest.raises(TransportRefused, match="NODE_CERTIFICATE_MISMATCH"):
        fetch_certificate("127.0.0.1", device.config.port, expected_fingerprint="0" * 64)


def test_a_device_that_is_not_the_one_of_the_code_is_not_added(device: Device, settings: Settings) -> None:
    with pytest.raises(DeviceError, match="NODE_CERTIFICATE_MISMATCH"):
        add_device(settings, device.code.model_copy(update={"fingerprint": "ab" * 32}))
    assert not registry_path(settings).exists()
    add_device(settings, device.code)
    with pytest.raises(DeviceError, match="DEVICE_ALREADY_REGISTERED"):
        add_device(settings, device.code)


def test_plain_http_is_for_this_computer_only() -> None:
    node_http("http://127.0.0.1:8765").close()
    with pytest.raises(TransportRefused, match="NODE_TRANSPORT_NOT_ENCRYPTED"):
        node_http("http://192.168.1.20:8765")


@pytest.mark.parametrize(("endpoint", "says"), [
    ("https://192.168.1.20:8765", "NOT_PINNED: any certificate that this computer's system trusts is accepted"),
    ("http://127.0.0.1:8765", "NONE: plain http"), ("http://192.168.1.20:8765", "NONE: plain http")])
def test_the_list_names_a_device_without_a_pinned_certificate(settings: Settings, endpoint: str, says: str) -> None:
    """Such a registration was written by hand: a join code always brings the certificate."""
    node = NodeRegistration(node_id="lcn-" + "a" * 20, endpoint=endpoint, auth_ref="secretref://env/PADOS_NODE_KEY")
    change_registry(registry_path(settings), lambda now: with_node(now, node))
    [listed] = json.loads(CLI.invoke(command.node_app, ["list"]).stdout)["devices"]
    assert listed["certificate"] == says


def test_an_old_plain_registration_is_reported_and_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = home_settings(tmp_path)
    registry = load_registry(registry_path(settings))
    reference = NodeCredentialStore(registry.state_dir).save("old", "c" * 40)
    old = NodeRegistration(node_id="lcn-" + "a" * 20, endpoint="http://192.168.1.20:8765", auth_ref=reference)
    monkeypatch.setattr("httpx.Client.request", lambda *a, **k: pytest.fail("nothing may be sent"))
    evidence = NodeProber(registry).probe(old)
    assert (evidence["state"], evidence["reasons"]) == ("UNAUTHORIZED", ["NODE_TRANSPORT_NOT_ENCRYPTED"])


def test_a_listener_beyond_this_computer_needs_tls_and_a_named_private_address(tmp_path: Path) -> None:
    config, _ = set_up(tmp_path / "device")
    assert config.bind_host == "127.0.0.1" and config.endpoint.startswith("https://127.0.0.1:")
    bare = config.model_copy(update={"bind_host": "192.168.1.20", "allow_lan": True, "tls_certificate": None,
                                     "tls_private_key": None})
    with pytest.raises(PermissionError, match="NODE_TLS_REQUIRED_OFF_LOOPBACK"):
        validate_bind(bare)
    validate_bind(config.model_copy(update={"bind_host": "192.168.1.20", "allow_lan": True}))
    for index, address in enumerate(("0.0.0.0", "8.8.8.8", "100.64.0.9", "my-computer.local")):
        with pytest.raises(DeviceError, match="DEVICE_ADDRESS_REFUSED"):
            init_node(tmp_path / f"refused-{index}", NodePlan("n", address, 8765, False, (TEST_SERVER,)), now=lambda: NOW)


def test_the_overlay_range_needs_the_owners_word() -> None:
    address = "100.101.102.103"
    assert not is_private_host(address, allow_lan=True) and is_private_host(address, allow_lan=False, allow_overlay=True)
    assert private_http_url(f"https://{address}:8765") is None
    values: dict[str, Any] = {"node_id": "lcn-" + "a" * 20, "endpoint": f"https://{address}:8765",
                              "auth_ref": "secretref://pados-node/x"}
    with pytest.raises(ValidationError):
        NodeRegistration.model_validate(values)
    assert NodeRegistration.model_validate({**values, "allow_overlay": True}).endpoint == values["endpoint"]
    for outside in ("100.63.255.255", "100.128.0.1", "8.8.8.8"):
        assert not is_private_host(outside, allow_lan=True, allow_overlay=True)
    assert not is_private_host("::ffff:100.64.0.1", allow_lan=False, allow_overlay=True)


# -- secrets ----------------------------------------------------------------------------------------------------

def test_the_secrets_lie_in_owner_only_files(tmp_path: Path) -> None:
    config, code = set_up(tmp_path / "device")
    assert config.tls_private_key is not None
    credential = config.state_dir / "credentials" / "self.secret"
    for path in (config.tls_private_key, credential, credential.parent):
        assert fs_security.problem(path) is None
    assert code.credential not in (tmp_path / "device" / "node.json").read_text(encoding="utf-8")
    assert code.credential not in repr(code)
    assert join_code(tmp_path / "device", now=lambda: NOW) == code
    with pytest.raises(DeviceError, match="DEVICE_ALREADY_SET_UP"):
        set_up(tmp_path / "device")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_a_credential_folder_open_to_others_gives_nothing(tmp_path: Path) -> None:
    store = NodeCredentialStore(tmp_path)
    reference = store.save("n", "c" * 40)
    store.directory.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)
    assert NodeSecretResolver(tmp_path).resolve(reference) is None


@pytest.mark.parametrize("text", ["", "PADOS-DEVICE-1.", "PADOS-DEVICE-1.%%%", "other", "PADOS-DEVICE-1." + "A" * 3000,
                                  "PADOS-DEVICE-1." + base64.urlsafe_b64encode(b'{"node_id":"x"}').decode()])
def test_a_broken_join_code_is_refused_without_repeating_it(text: str) -> None:
    with pytest.raises(DeviceError) as refused:
        decode_join_code(text)
    assert str(refused.value) == "JOIN_CODE_INVALID"


@pytest.mark.parametrize("endpoint", ["http://192.168.1.2:8765", "https://example.com", "https://8.8.8.8", "https://100.64.0.2",
                                      "https://user@192.168.1.2"])
def test_a_join_code_cannot_point_anywhere_else(tmp_path: Path, endpoint: str) -> None:
    _, code = set_up(tmp_path / "device", free_port())
    changed = code.model_copy(update={"endpoint": endpoint})
    with pytest.raises(DeviceError, match="JOIN_CODE_INVALID"):
        decode_join_code(changed.encode())


def test_a_check_measures_and_records(device: Device, settings: Settings) -> None:
    node, _ = add_device(settings, device.code)
    _, evidence = check_device(settings, node.node_id)
    assert evidence["last_successful_check"]
