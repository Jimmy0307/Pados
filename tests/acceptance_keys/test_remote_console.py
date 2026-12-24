# SPDX-License-Identifier: AGPL-3.0-only
"""The Remote console with the same keys: ``pados remote init|serve|status`` and the shared registry."""
from __future__ import annotations

import errno
import json
import secrets
import socket
import threading
from contextlib import suppress
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from pados.acceptance_keys import cli
from pados.acceptance_keys.actors import ActorsWithKeys
from pados.acceptance_keys.registry import REGISTRY_FILE, KeyRegistry
from pados.acceptance_keys.service import KeyService
from pados.cli.main import app
from pados.config import Settings, get_settings
from pados.identity import person
from pados.identity.audit import IdentityAudit
from pados.install.listener_probe import remote_console_answers
from pados.remote import commands, own_config
from pados.remote.auth import RemoteActorRegistry
from pados.remote.config import RemoteConfig
from pados.remote.own_config import RemoteSetupError, place_for
from pados.remote.step_up import StepUpError
from tests.remote.presence_support import SoftwareAuthenticator, verifier
from tests.remote.remote_slice_support import PROJECT, build_slice, hardened_settings

PROJECTS = (("11111111-1111-1111-1111-111111111111", "Garden"), ("22222222-2222-2222-2222-222222222222", "Kitchen"))


def key_service(directory: Path) -> KeyService:
    registry = KeyRegistry.at(directory)
    return KeyService(registry, IdentityAudit(directory))


def hold(service: KeyService, key: SoftwareAuthenticator, *, rp_id: str = "localhost") -> str:
    made = service.hold(key.descriptor(), rp_id=rp_id, actor_id="owner", place="REMOTE:owner", surface="REMOTE")
    return str(made["key_id"])


def configured(*keys: SoftwareAuthenticator) -> RemoteActorRegistry:
    return RemoteActorRegistry.from_mapping({"actors": [{
        "actor_id": "owner", "credential_hash": "A" * 64, "projects": [PROJECT], "may_approve": True,
        "presence_credentials": [item.descriptor() for item in keys]}]})


def ids(actors: RemoteActorRegistry) -> set[str]:
    owner = actors.get("owner")
    assert owner is not None
    return {item.credential_id for item in owner.presence_credentials}


def test_the_remote_console_reads_the_shared_keys_at_once(tmp_path: Path) -> None:
    service, by_hand, registered = key_service(tmp_path / "id"), SoftwareAuthenticator(), SoftwareAuthenticator()
    actors = ActorsWithKeys(configured(by_hand), service.registry, "localhost")
    key_id = hold(service, registered)
    assert ids(actors) == {by_hand.descriptor()["credential_id"]}  # a waiting key counts nowhere
    service.confirm(service.waiting(key_id), "tester")
    assert ids(actors) == {item.descriptor()["credential_id"] for item in (by_hand, registered)}
    assert ids(ActorsWithKeys(configured(), service.registry, "console.example")) == set()  # another name, another key
    service.revoke("owner", key_id)
    assert ids(actors) == {by_hand.descriptor()["credential_id"]}


def _reset(monkeypatch: pytest.MonkeyPatch, service: KeyService, path: Path) -> str:
    monkeypatch.setattr(cli, "_service", lambda: service)
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, PADOS_REMOTE_CONFIG=str(path)))
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda _prompt: cli.RESET_WORD)
    done = CliRunner().invoke(app, ["key", "reset"])
    assert done.exit_code == 0, done.output
    return done.output


def test_reset_also_revokes_the_keys_that_stand_in_the_remote_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, by_hand, registered = key_service(tmp_path / "id"), SoftwareAuthenticator(), SoftwareAuthenticator()
    path = tmp_path / "remote.json"
    path.write_text(json.dumps({
        "bind_host": "127.0.0.1", "staging_root": str(tmp_path), "ledger_path": str(tmp_path / "ledger"),
        "presence": {"rp_id": "localhost", "origins": ["http://localhost:8443"]},
        "actors": [{"actor_id": "owner", "credential_hash": "A" * 64, "projects": [PROJECT], "may_approve": True,
                    "presence_credentials": [by_hand.descriptor()]}]}), encoding="utf-8")
    actors = ActorsWithKeys(RemoteConfig.load(str(path)).registry, service.registry, "localhost")
    service.confirm(service.waiting(hold(service, registered)), "tester")
    assert len(ids(actors)) == 2
    assert "No key counts now" in _reset(monkeypatch, service, path) and ids(actors) == set()
    service.registry.path.write_text("{", encoding="utf-8")  # with it, the list of revoked keys is lost
    _reset(monkeypatch, service, path)
    assert ids(actors) == set()
    path.write_text("{", encoding="utf-8")
    said = _reset(monkeypatch, service, path)
    assert "are not revoked" in said and "No key counts now" not in said


ROW = {"actor_id": "owner", "credential_hash": "A" * 64, "projects": [], "presence_credentials": []}
FILE = {"bind_host": "127.0.0.1", "staging_root": "s", "ledger_path": "l", "actors": [ROW]}
DAMAGED: dict[str, object] = {
    "a list": [], "null": None, "a number": 3, "a text": "x", "no actors": {**FILE, "actors": None}, "actors are a text": {**FILE, "actors": "x"},
    "an actor is null": {**FILE, "actors": [None]}, "an actor is a list": {**FILE, "actors": [[]]}, "an empty actor": {**FILE, "actors": [{}]},
    "no hash": {**FILE, "actors": [{key: value for key, value in ROW.items() if key != "credential_hash"}]},
    "no id": {**FILE, "actors": [{key: value for key, value in ROW.items() if key != "actor_id"}]},
    "projects are a number": {**FILE, "actors": [{**ROW, "projects": 1}]}, "keys are null": {**FILE, "actors": [{**ROW, "presence_credentials": None}]},
    "a key is null": {**FILE, "actors": [{**ROW, "presence_credentials": [None]}]},
    "a key is empty": {**FILE, "actors": [{**ROW, "presence_credentials": [{}]}]}, "presence is a list": {**FILE, "presence": [1]},
    "a port is a text": {**FILE, "port": "x"}, "workspaces are a number": {**FILE, "project_workspaces": 7},
    "raw: nothing": b"", "raw: cut": b'{"actors": [{"act', "raw: no text": b"\xff\xfe\x00\x80", "raw: too deep": b"[" * 200_000}


@pytest.mark.parametrize("shape", [*DAMAGED, "a folder", "no file"])
def test_reset_revokes_the_keys_whatever_is_wrong_with_the_remote_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shape: str) -> None:
    service, registered, path = key_service(tmp_path / "id"), SoftwareAuthenticator(), tmp_path / "remote.json"
    service.confirm(service.waiting(hold(service, registered)), "tester")
    content = DAMAGED.get(shape)
    if shape == "a folder":
        path.mkdir()
    elif shape != "no file":
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
    said = _reset(monkeypatch, service, path)
    assert "are not revoked" in said and str(path) in said.replace("\n", "") and "No key counts now" not in said
    assert "does not start with this file" in said
    assert [item.status for item in service.registry.load()] == ["REVOKED"]


def test_reset_warns_when_the_console_starts_with_keys_that_it_cannot_revoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*_: object) -> None:
        raise ValueError("a text of the file")

    service, path = key_service(tmp_path / "id"), tmp_path / "remote.json"
    path.write_text(json.dumps({**FILE, "actors": []}), encoding="utf-8")
    monkeypatch.setattr("pados.acceptance_keys.cli.revoked_records", fails)
    said = _reset(monkeypatch, service, path)
    assert "still count there" in said and "ValueError" in said and "a text of the file" not in said and "does not start" not in said


def test_keys_of_localhost_count_only_in_the_listener_that_holds_the_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import actors
    from pados.remote.deployment import ListenerAttestation

    assert actors.shared_name("localhost") is None  # the Control Center: another program may sit on the listener's port
    assert actors.shared_name("home.example") == "home.example"
    monkeypatch.setattr(actors, "listener_attestation", lambda: ListenerAttestation("127.0.0.1", 8089))
    assert actors.shared_name("localhost") == "localhost"


def test_a_key_revoked_here_does_not_come_back_through_the_configuration(tmp_path: Path) -> None:
    service, key = key_service(tmp_path / "id"), SoftwareAuthenticator()
    key_id = hold(service, key)
    service.confirm(service.waiting(key_id), "tester")
    service.revoke("owner", key_id)
    assert ids(ActorsWithKeys(configured(key), service.registry, "localhost")) == set()


def test_a_changed_key_file_takes_every_key_away(tmp_path: Path) -> None:
    service, key = key_service(tmp_path / "id"), SoftwareAuthenticator()
    hold(service, SoftwareAuthenticator())
    (tmp_path / "id" / REGISTRY_FILE).write_text("{}", encoding="utf-8")
    assert ids(ActorsWithKeys(configured(key), service.registry, "localhost")) == set()


def test_registering_in_the_remote_console_also_waits_for_the_terminal(tmp_path: Path) -> None:
    from pados.remote.deployment import check_remote_deployment
    from pados.remote.routes import register_remote_routes

    remote, service = build_slice(tmp_path), key_service(tmp_path / "id")
    settings = hardened_settings()
    site = FastAPI()
    register_remote_routes(site, settings, service=remote.service, nodes=lambda: {}, keys=service,
                           deployment=check_remote_deployment(settings, remote_bind_host="127.0.0.1"))
    client = TestClient(site)
    options = client.post("/remote/v1/presence/enrollment-options", headers=remote.owner_headers).json()["public_key"]
    made = client.post("/remote/v1/presence/enrollment-descriptor", headers=remote.owner_headers, json={
        "registration": SoftwareAuthenticator().registration(options), "challenge": options["challenge"], "label": "Phone"})
    assert made.status_code == 200, made.text
    key = made.json()["key"]
    assert key["status"] == "PENDING" and len(key["check_code"]) == 9 and key["confirm_command"] == f"pados key confirm {key['key_id']}"
    assert service.waiting(key["key_id"]).registered_from == "REMOTE:owner"


def test_a_proof_of_a_key_that_was_revoked_since_is_not_spent(tmp_path: Path) -> None:
    from pados.remote.step_up import ApprovalTarget, InMemoryStepUpStore, StepUpAction, StepUpBinding, StepUpService

    key = SoftwareAuthenticator()
    step_up = StepUpService(InMemoryStepUpStore(), verifier())
    session = step_up.open_session("owner")["session_id"]
    binding = StepUpBinding("owner", session, StepUpAction.APPROVE, ApprovalTarget(
        "a", "RESULT_CANDIDATE", "p", "t", None, "candidate:x", "d", "INTERNAL", 1, "candidate:x"))
    known = RemoteActorRegistry.from_mapping({"actors": [{"actor_id": "owner", "credential_hash": "A" * 64,
                                                         "presence_credentials": [key.descriptor()]}]}).get("owner")
    assert known is not None
    issued = step_up.issue_challenge(binding, known.presence_credentials)
    proof = step_up.verify_presence(challenge_id=issued["challenge_id"], actor_id="owner", session_id=session, approval_ref="a",
                                    assertion=key.assertion(issued["public_key"]), credentials=known.presence_credentials)
    with pytest.raises(StepUpError, match="APPROVAL_PROOF_KEY_REVOKED"):
        step_up.consume(proof["proof_ref"], binding, ())
    assert step_up.consume(proof["proof_ref"], binding, known.presence_credentials).status == "CONSUMED"


# --- where it may listen -------------------------------------------------------------------------------------------

def test_only_this_computer_by_default() -> None:
    place = place_for("127.0.0.1", 8089, None)
    assert (place.address, place.rp_id) == ("127.0.0.1", "localhost")
    # Only its own port: whoever sits on the port of a stopped Control Center must not be a place for keys.
    assert place.origins == ("http://localhost:8089",)


@pytest.mark.parametrize(("address", "origin", "refusal"), [
    ("0.0.0.0", "https://a.example", "ADDRESS_NOT_PRIVATE"), ("::", "https://a.example", "ADDRESS_NOT_PRIVATE"),
    ("8.8.8.8", "https://a.example", "ADDRESS_NOT_PRIVATE"), ("my-pc", None, "ADDRESS_INVALID"),
    ("100.64.0.10", None, "HTTPS_ORIGIN_REQUIRED"), ("100.64.0.10", "http://a.example", "HTTPS_ORIGIN_REQUIRED"),
    ("100.64.0.10", "http://localhost:8089", "HTTPS_ORIGIN_REQUIRED"), ("127.0.0.1", "http://a.example", "HTTPS_ORIGIN_REQUIRED"),
    ("127.0.0.1", "http://127.0.0.1:8089", "ORIGIN_NEEDS_A_NAME"), ("100.64.0.10", "https://100.64.0.10", "ORIGIN_NEEDS_A_NAME"),
    ("127.0.0.1", "https://a.example/path", "ORIGIN_INVALID"), ("127.0.0.1", "https://u:p@example.com", "ORIGIN_INVALID"),
    ("127.0.0.1", "https://a.example:99999", "ORIGIN_INVALID"), ("127.0.0.1", "ftp://a.example", "ORIGIN_INVALID")])
def test_unsafe_places_are_refused(address: str, origin: str | None, refusal: str) -> None:
    with pytest.raises(RemoteSetupError, match=f"^{refusal}$"):
        place_for(address, 8089, origin)


def test_a_private_address_behind_https() -> None:
    place = place_for("100.64.0.10", 9000, "https://Home.example:8443")
    assert (place.address, place.port, place.origins, place.rp_id) == (
        "100.64.0.10", 9000, ("https://home.example:8443",), "home.example")


# --- the commands --------------------------------------------------------------------------------------------------

@pytest.fixture
def owned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    settings = hardened_settings().model_copy(update={"identity_store_dir": str(tmp_path / "local" / "identity")})
    monkeypatch.setattr(commands, "get_settings", lambda: settings)
    monkeypatch.setattr(own_config, "project_ids", lambda _settings: PROJECTS)
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda _prompt: "yes")
    return settings


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def serve_config() -> str:
    from pados import config

    return str(config.get_settings().remote_config)


def run(*words: str) -> tuple[int, str]:
    done = CliRunner().invoke(app, ["remote", *words])
    return done.exit_code, done.output


def test_init_writes_a_configuration_that_the_server_accepts(owned: Settings, tmp_path: Path) -> None:
    code, output = run("init")
    assert code == 0, output
    path = tmp_path / "local" / "remote" / "remote.json"
    config = RemoteConfig.load(str(path))
    assert (config.bind_host, config.port, config.presence_rp_id) == ("127.0.0.1", 8089, "localhost")
    access = output.split("Access code: ")[1].split()[0]
    session = config.registry.authenticate("owner", access)
    assert session.actor.may_approve and session.actor.projects == {item[0] for item in PROJECTS}
    assert access not in path.read_text(encoding="utf-8")
    # A second run keeps the access code and does not show it again.
    code, output = run("init", "--port", "9001", "--project", PROJECTS[0][0])
    again = RemoteConfig.load(str(path))
    assert code == 0 and "Access code" not in output and again.port == 9001
    assert again.registry.authenticate("owner", access).actor.projects == {PROJECTS[0][0]}
    # A new code only when it is asked for; the old one ends.
    new = run("init", "--new-code")[1].split("Access code: ")[1].split()[0]
    last = RemoteConfig.load(str(path)).registry
    assert new != access and last.authenticate("owner", new).actor.may_approve
    with pytest.raises(PermissionError):
        last.authenticate("owner", access)


def test_init_needs_a_person_and_a_known_project(owned: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "PROJECT_NOT_FOUND" in run("init", "--project", "nope")[1]
    assert "HTTPS_ORIGIN_REQUIRED" in run("init", "--address", "100.64.0.10")[1]
    monkeypatch.setattr(person, "_at_terminal", lambda: False)
    code, output = run("init")
    assert code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in output
    assert not (tmp_path / "local" / "remote").exists()


def test_status_says_how_it_stands(owned: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert json.loads(run("status", "--json")[1]) == {"state": "NOT_SET_UP", "next": "pados remote init"}
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    run("init", "--port", str(free))
    path = tmp_path / "local" / "remote" / "remote.json"
    with_config = owned.model_copy(update={"remote_config": str(path)})
    state = commands.remote_state(with_config)
    assert (state["state"], state["keys"], state["next"]) == ("STOPPED", 0, "pados remote serve")
    weak = with_config.model_copy(update={"db_password": Settings.model_fields["db_password"].default})
    assert commands.remote_state(weak)["state"] == "BLOCKED"
    path.write_text("{}", encoding="utf-8")
    assert commands.remote_state(with_config)["state"] == "CONFIGURATION_INVALID"


def test_serve_without_a_configuration_says_what_to_run(owned: Settings) -> None:
    code, output = run("serve")
    assert code == 1 and "pados remote init" in output


def test_an_installation_uses_the_file_that_init_wrote(tmp_path: Path) -> None:
    from pados.install.home import owner_paths

    assert "PADOS_REMOTE_CONFIG" not in owner_paths(tmp_path)
    path = tmp_path / "data" / "local" / "remote" / "remote.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")
    assert owner_paths(tmp_path)["PADOS_REMOTE_CONFIG"] == str(path)


def test_the_listener_offers_only_the_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.install import serve
    from pados.remote import app as remote_app

    for name in ("remote.html", "operator.html", "index.html", "assets/a.js"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(serve, "ui_directory", lambda: tmp_path)
    monkeypatch.setattr(remote_app, "create_remote_app", FastAPI)
    client = TestClient(commands.console_app())
    assert client.get("/ui/remote.html").status_code == client.get("/ui/assets/a.js").status_code == 200
    for hidden in ("/ui/operator.html", "/ui/", "/ui/OPERATOR.HTML", "/ui/./operator.html", "/ui/index.html"):
        assert client.get(hidden).status_code == 404, hidden


# --- localhost -----------------------------------------------------------------------------------------------------

def test_the_server_takes_both_loopback_addresses_and_nothing_else() -> None:
    from pados.acceptance_keys.origins import localhost_is_ours
    from pados.install.serve import loopback_sockets

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    sockets = loopback_sockets("127.0.0.1", port)
    assert sockets is not None
    try:
        assert {item.getsockname()[0] for item in sockets} <= {"127.0.0.1", "::1"}
        assert localhost_is_ours(port)
        assert loopback_sockets("127.0.0.1", port) is None  # uvicorn then reports the port in use
        assert loopback_sockets("100.64.0.10", port) is None
    finally:
        for item in sockets:
            item.close()


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_a_foreign_listener_on_the_ipv6_loopback_is_noticed() -> None:
    from pados.acceptance_keys.origins import localhost_is_ours, take_ipv6_loopback

    with socket.socket(socket.AF_INET6) as foreign:
        foreign.bind(("::1", 0))
        foreign.listen(1)
        port = foreign.getsockname()[1]
        assert take_ipv6_loopback(port) is None and not localhost_is_ours(port)
    # A page that it served while it was there may still be open, so the name stays foreign until a restart.
    assert not localhost_is_ours(port)


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_only_a_server_that_listens_on_the_ipv6_loopback_owns_the_name() -> None:
    """A program at [::] that starts later gets every localhost connection of a server that has only 127.0.0.1."""
    from pados.acceptance_keys.origins import localhost_is_ours

    with socket.socket() as ours:
        ours.bind(("127.0.0.1", 0))
        ours.listen(1)
        port = ours.getsockname()[1]
        assert not localhost_is_ours(port)
        with socket.socket(socket.AF_INET6) as foreign:
            foreign.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)  # the default on Windows, possible everywhere
            foreign.bind(("::", port))
            foreign.listen(1)
            assert not localhost_is_ours(port)


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_a_later_program_at_every_address_gets_no_localhost_connection() -> None:
    from pados.install.serve import loopback_sockets

    port = free_port()
    sockets = loopback_sockets("127.0.0.1", port)
    assert sockets is not None and len(sockets) == 2
    try:
        with socket.socket(socket.AF_INET6) as foreign, suppress(OSError):
            foreign.bind(("::", port))
            foreign.listen(1)
        with socket.create_connection(("::1", port), timeout=5):
            sockets[1].settimeout(5)
            sockets[1].accept()[0].close()
    finally:
        for item in sockets:
            item.close()


def test_a_computer_without_ipv6_has_no_address_to_lose(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import origins

    def none(_port: int) -> socket.socket:
        raise OSError(errno.EADDRNOTAVAIL, "no such address")

    monkeypatch.setattr(origins, "_listening", none)
    assert origins.localhost_is_ours(free_port())


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_pados_serve_from_a_checkout_holds_both_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from pados.acceptance_keys.origins import localhost_is_ours
    from pados.cli import main as cli

    port, held = free_port(), []

    class Server:
        started = True

        def __init__(self, _config: object) -> None:
            """Stands for uvicorn."""

        def run(self, sockets: list[socket.socket] | None = None) -> None:
            held.extend(item.getsockname()[:2] for item in sockets or [])
            for item in sockets or []:
                item.close()

    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr(uvicorn, "run", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(
        PADOS_CONTROL_API_TOKEN_HASH="AB" * 32, PADOS_API_PORT=port))
    done = CliRunner().invoke(app, ["serve"])
    assert done.exit_code == 0, done.output
    assert held == [("127.0.0.1", port), ("::1", port)] and localhost_is_ours(port)


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_the_start_records_whose_name_localhost_is(tmp_path: Path) -> None:
    from pados.install import serve

    port = free_port()
    with socket.socket(socket.AF_INET6) as foreign:
        foreign.bind(("::1", port))
        foreign.listen(1)
        sockets = serve.loopback_sockets("127.0.0.1", port)
        assert sockets is not None
        serve.record_localhost(tmp_path, "instance-a", port)
        for item in sockets:
            item.close()
    assert (tmp_path / serve.LOCALHOST_FILE).read_text(encoding="utf-8") == "instance-a taken"


class Served:
    """Stands for uvicorn: keeps where it was asked to serve, and what was held while it ran."""

    def __init__(self) -> None:
        self.addresses: set[str] = set()
        self.app: Any = None

    def __call__(self, app: Any) -> Served:
        self.app = app
        return self

    def run(self, sockets: list[socket.socket]) -> None:
        self.addresses = {str(item.getsockname()[0]) for item in sockets}
        port = sockets[0].getsockname()[1]
        for address, family in (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)):
            if address in self.addresses:
                with socket.socket(family) as foreign, pytest.raises(OSError):
                    foreign.bind((address, port))


@pytest.fixture
def ready(owned: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    """A configuration for this computer on a free port."""
    port = free_port()
    assert run("init", "--port", str(port))[0] == 0
    settings = owned.model_copy(update={"remote_config": str(tmp_path / "local" / "remote" / "remote.json"),
                                        "log_dir": str(tmp_path / "logs")})
    monkeypatch.setattr("pados.config.get_settings", lambda: settings)
    return port


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_the_listener_holds_the_whole_name_localhost(ready: int) -> None:
    from pados.remote import serve

    served = Served()
    assert serve.serve(port=ready, app_factory=FastAPI, server_factory=served) == 0
    assert served.addresses == {"127.0.0.1", "::1"}


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this computer")
def test_the_listener_does_not_start_beside_a_program_at_localhost(ready: int) -> None:
    from pados.remote import serve

    with socket.socket(socket.AF_INET6) as foreign:
        foreign.bind(("::1", ready))
        foreign.listen(1)
        with pytest.raises(serve.LaunchRefused, match="REMOTE_LOCALHOST_NAME_TAKEN"):
            serve.serve(port=ready, app_factory=FastAPI, server_factory=Served())
    with socket.socket() as again:  # nothing is left behind
        again.bind(("127.0.0.1", ready))


def test_the_listener_stays_on_the_port_that_the_keys_name(ready: int) -> None:
    from pados.remote import serve

    with pytest.raises(serve.LaunchRefused, match="REMOTE_PORT_DIFFERS"):
        serve.serve(port=free_port(), app_factory=FastAPI, server_factory=Served())


def test_a_private_address_behind_https_gives_nothing_over_plain_http() -> None:
    from pados.remote.serve import HttpsOnly

    site = FastAPI()

    @site.get("/ui/remote.html")
    def page() -> str:
        return "page"

    behind = TestClient(HttpsOnly(site, "https://home.example"), base_url="http://100.64.0.10:8089")
    refused = behind.get("/ui/remote.html")
    assert refused.status_code == 403 and "https://home.example" in refused.text and "page" not in refused.text
    assert behind.get("/ui/remote.html", headers={"X-Forwarded-Proto": "http"}).status_code == 403
    assert behind.get("/ui/remote.html", headers={"X-Forwarded-Proto": "https"}).status_code == 200


def test_the_listener_guards_a_private_address_behind_https(ready: int, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.remote import serve
    from pados.remote.config import RemoteConfig

    place = place_for("100.64.0.10", ready, "https://home.example")
    config = replace(RemoteConfig.load(str(serve_config())), bind_host=place.address,
                     presence_rp_id=place.rp_id, presence_origins=place.origins)
    monkeypatch.setattr(RemoteConfig, "load", lambda _path: config)
    monkeypatch.setattr(serve, "bind_listener", lambda _host, port: socket.create_server(("127.0.0.1", port)))
    monkeypatch.setattr(serve, "attest_listener", lambda *_a, **_k: None)
    served = Served()
    serve.serve(port=ready, app_factory=FastAPI, server_factory=served)
    assert isinstance(served.app, serve.HttpsOnly)


def test_no_other_page_may_frame_the_pages(tmp_path: Path) -> None:
    from pados.install.ui_files import ConsoleFiles, UiFiles

    (tmp_path / "remote.html").write_text("x", encoding="utf-8")
    for files in (UiFiles, ConsoleFiles):
        site = FastAPI()
        site.mount("/ui", files(directory=tmp_path, html=True))
        answer = TestClient(site).get("/ui/remote.html")
        assert answer.headers["X-Frame-Options"] == "DENY"
        assert answer.headers["Content-Security-Policy"] == "frame-ancestors 'none'"


def test_keys_belong_to_the_own_port_unless_the_owner_names_another(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys.origins import key_origins

    monkeypatch.delenv("PADOS_IDENTITY_ALLOWED_ORIGINS", raising=False)
    monkeypatch.setenv("PADOS_CONTROL_API_TOKEN_HASH", secrets.token_hex(32))
    assert key_origins(Settings(PADOS_API_PORT=9000)) == ("http://localhost:9000",)
    named = Settings(PADOS_API_PORT=9000, PADOS_IDENTITY_ALLOWED_ORIGINS="http://127.0.0.1:9000,http://localhost:5173")
    assert key_origins(named) == ("http://localhost:9000", "http://localhost:5173")
    get_settings.cache_clear()


@pytest.mark.parametrize(("status", "running"), [(401, True), (200, False), (404, False)])
def test_only_the_remote_console_counts_as_running(status: int, running: bool) -> None:
    class Answer(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            """No output in the test run."""

    server = HTTPServer(("127.0.0.1", 0), Answer)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert remote_console_answers("127.0.0.1", port) is running
    finally:
        server.shutdown()
        server.server_close()
    assert remote_console_answers("127.0.0.1", port) is False


@pytest.mark.parametrize("host", ["93.184.216.34", "169.254.169.254", "0.0.0.0", "example.com", ""])  # noqa: S104
def test_the_probe_asks_only_loopback_and_private_addresses(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_a: object, **_k: object) -> None:
        raise AssertionError("no connection")

    monkeypatch.setattr(socket, "create_connection", never)
    with pytest.raises(ValueError, match="PROBE_ADDRESS_NOT_PRIVATE"):
        remote_console_answers(host, 8099)
