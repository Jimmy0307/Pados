# SPDX-License-Identifier: AGPL-3.0-only
"""The one key store of PADOS. On Windows the round trip uses the real Credential Manager, under a prefix of its own; the
Secret Service of Linux is played by a small program that keeps the rules of ``secret-tool``."""
from __future__ import annotations

import json
import sys
from collections.abc import Iterator
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from typer.testing import CliRunner

from pados.cli import provider_key
from pados.cli.main import app
from pados.enterprise import key_store, os_key_store
from pados.enterprise.key_store import (
    CONTROL_TOKEN,
    DATABASE,
    InstallationSecrets,
    KeyStore,
    KeyStoreError,
    ProviderKeyResolver,
)
from pados.enterprise.os_key_store import Backend, CredentialManager, SecretService
from pados.enterprise.secrets import SecretValue

WINDOWS = sys.platform == "win32"
HOST = "https://api.example.com"
NAME, FIRST, SECOND = "EXAMPLE_API_KEY", "synthetic-key-one", "synthetic-key-two"


@pytest.fixture(autouse=True)
def no_key_store() -> None:
    """These tests use the real store under a prefix of their own (``tests/conftest.py`` closes it for all others)."""


class Desktop:
    """What ``secret-tool`` does with its entries: attributes are the key, and a search needs all it names to be equal."""

    def __init__(self) -> None:
        self.items: list[tuple[dict[str, str], bytes]] = []
        self.calls: list[list[str]] = []

    def run(self, arguments: list[str], given: bytes | None, _seconds: int) -> tuple[int, bytes]:
        self.calls.append(arguments)
        verb, rest = arguments[1], [item for item in arguments[2:] if not item.startswith("--label=")]
        wanted = dict(zip(rest[::2], rest[1::2], strict=True))
        found = [item for item in self.items if wanted.items() <= item[0].items()]
        if verb == "lookup":
            return (0, found[0][1]) if found else (1, b"")
        self.items = [item for item in self.items if (item[0] != wanted if verb == "store" else item not in found)]
        if verb == "store":
            self.items.append((wanted, given or b""))
        return 0, b""


@pytest.fixture
def desktop() -> Desktop:
    return Desktop()


@pytest.fixture(params=["windows", "linux"])
def backend(request: pytest.FixtureRequest, tmp_path: Path, desktop: Desktop) -> Iterator[Backend]:
    if request.param == "linux":
        yield SecretService("test", tmp_path / "config" / "key-names.json", "secret-tool", desktop.run)
        return
    if not WINDOWS:
        pytest.skip("Windows Credential Manager")
    made = CredentialManager(f"PADOS-test/{uuid4().hex}/")
    yield made
    for item in made.entries():
        made.delete(item.name)


@pytest.fixture
def store(backend: Backend) -> KeyStore:
    return KeyStore(backend)


def test_a_key_is_saved_replaced_and_deleted(store: KeyStore) -> None:
    assert store.read(NAME, HOST) is None and store.names() == () and store.delete(NAME) is False
    store.save(NAME, SecretValue(FIRST), HOST)
    store.save(NAME, SecretValue(SECOND), HOST)
    found = store.read(NAME, HOST)
    assert found is not None and found.reveal() == SECOND and SECOND not in repr(found)
    listed = store.names()
    assert [item.name for item in listed] == [NAME] and SECOND not in repr(listed)
    assert abs(datetime.now(UTC) - listed[0].saved_at) < timedelta(minutes=2)
    assert store.delete(NAME) is True and store.read(NAME, HOST) is None


def test_a_saved_key_goes_only_to_the_address_it_was_saved_for(store: KeyStore) -> None:
    ref = f"secretref://env/{NAME}"
    store.save(NAME, SecretValue(FIRST), "https://API.example.com/v1/chat")
    assert store.names()[0].address == HOST
    for same in (HOST, "https://api.example.com:443/other", "https://api.example.com./"):
        assert ProviderKeyResolver(same, {}, store).resolve(ref) is not None
    for other in ("https://evil.example.net", "http://api.example.com", "https://api.example.com:8443", "https://api.example.com.evil.example.net",
                  f"{HOST}{'@'}evil.example.net", "", "file:///x"):
        assert ProviderKeyResolver(other, {}, store).resolve(ref) is None
    with pytest.raises(KeyStoreError, match="PROVIDER_KEY_FOR_ANOTHER_ADDRESS"):
        store.read(NAME, "https://evil.example.net")


def test_the_environment_comes_first_and_reserved_names_never_resolve(store: KeyStore) -> None:
    store.save(NAME, SecretValue(FIRST), HOST)
    ref = f"secretref://env/{NAME}"
    from_store = ProviderKeyResolver(HOST, {}, store).resolve(ref)
    assert from_store is not None and from_store.reveal() == FIRST
    from_environment = ProviderKeyResolver(HOST, {NAME: "environment"}, store).resolve(ref)
    assert from_environment is not None and from_environment.reveal() == "environment"
    assert ProviderKeyResolver(HOST, {}, store).resolve("secretref://env/PADOS_DB_PASSWORD") is None
    assert ProviderKeyResolver(HOST, {}, store).resolve("secretref://vault/x") is None


@pytest.mark.parametrize(("name", "code"), [("lower", "PROVIDER_AUTH_ENV_NAME_INVALID"), ("sk-abcdefgh12345678", "PROVIDER_AUTH_ENV_NAME_INVALID"),
                                            ("PADOS_DB_PASSWORD", "PROVIDER_AUTH_ENV_RESERVED"), ("A/B", "PROVIDER_AUTH_ENV_NAME_INVALID")])
def test_only_the_name_of_a_key_is_a_name(name: str, code: str) -> None:
    with pytest.raises(KeyStoreError, match=code):
        key_store.checked_name(name)


@pytest.mark.parametrize("value", ["", "a b", "line\nbreak", "鍵", "x" * 1201])
def test_a_copying_mistake_is_not_a_key(value: str) -> None:
    with pytest.raises(KeyStoreError, match="PROVIDER_KEY_INVALID"):
        key_store.checked_key(value)


@pytest.mark.parametrize(("platform", "bus", "code"), [("darwin", "", "KEY_STORE_NOT_ON_THIS_SYSTEM"), ("linux", "", "KEY_STORE_NO_SECRET_SERVICE"),
                                                       ("linux", "unix:path=/run/user/1000/bus", "KEY_STORE_NO_SECRET_SERVICE")])
def test_without_a_store_every_action_is_refused_and_no_file_is_written(platform: str, bus: str, code: str, tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_key_store.sys, "platform", platform)
    monkeypatch.setattr(os_key_store, "find_program", lambda _name: None)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus)
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    for act in (lambda: KeyStore().names(), lambda: KeyStore().save(NAME, SecretValue(FIRST), HOST),
                lambda: InstallationSecrets(tmp_path).set(DATABASE, FIRST), lambda: InstallationSecrets(tmp_path).get(DATABASE)):
        with pytest.raises(KeyStoreError, match=code):
            act()
    assert list(tmp_path.rglob("*")) == []  # no plain file instead of a store
    assert ProviderKeyResolver(HOST, {}).resolve(f"secretref://env/{NAME}") is None
    assert ProviderKeyResolver(HOST, {NAME: "x"}).resolve(f"secretref://env/{NAME}") is not None
    monkeypatch.setattr(provider_key, "at_terminal", lambda: True)
    done = CliRunner().invoke(app, ["provider-key", "set", NAME, "--for", HOST])
    assert done.exit_code == 1 and code in done.output and "environment variable" in done.output


def test_secrets_of_the_installation_are_apart_from_the_keys_of_providers(backend: Backend, tmp_path: Path) -> None:
    kept, keys = InstallationSecrets(tmp_path, backend), KeyStore(backend)
    kept.set(DATABASE, FIRST)
    kept.set(CONTROL_TOKEN, SECOND)
    keys.save(NAME, SecretValue("synthetic-key-three"), HOST)
    assert kept.get(DATABASE) == FIRST and kept.get(CONTROL_TOKEN) == SECOND
    assert [item.name for item in keys.names()] == [NAME]  # the page and the commands of provider keys never show the others
    for name in (DATABASE, CONTROL_TOKEN, "PADOS_DB_PASSWORD"):
        assert ProviderKeyResolver(HOST, {}, keys).resolve(f"secretref://env/{name}") is None
    for name in (NAME, f"provider-key/{NAME}", "../x"):
        with pytest.raises(KeyStoreError, match="INSTALLATION_SECRET_UNKNOWN"):
            kept.get(name)
    with pytest.raises(KeyStoreError, match="INSTALLATION_SECRET_INVALID"):
        kept.set(DATABASE, "two\nlines")
    assert kept.remove(CONTROL_TOKEN) is True and kept.remove(CONTROL_TOKEN) is False
    assert key_store.delete_everything(tmp_path, backend) == 2 and backend.entries() == ()


def test_two_installations_and_a_checkout_have_their_own_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(key_store, "backend", lambda scope, _index: asked.append(scope) or SecretService(scope, tmp_path / scope, "t", Desktop().run))
    monkeypatch.delenv("PADOS_CONFIG_FILE", raising=False)
    KeyStore().names()
    monkeypatch.setenv("PADOS_CONFIG_FILE", "set by the installation")
    for folder in ("one", "two"):
        monkeypatch.setenv("PADOS_HOME", str(tmp_path / folder))
        KeyStore().names()
        InstallationSecrets(tmp_path / folder).get(DATABASE)
    assert asked[0] == "checkout" and asked[1] == asked[2] != asked[3] == asked[4] and "checkout" not in asked[1:]


def test_on_linux_a_value_is_in_no_argument_and_not_in_the_list_of_names(desktop: Desktop, tmp_path: Path) -> None:
    index = tmp_path / "config" / "key-names.json"
    keys = KeyStore(SecretService("test", index, "secret-tool", desktop.run))
    keys.save(NAME, SecretValue(FIRST), HOST)
    keys.save(NAME, SecretValue(SECOND), "https://other.example.com")  # one entry, for the new address only
    assert len(desktop.items) == 1 and keys.read(NAME, "https://other.example.com") is not None
    assert not any(value in text for value in (FIRST, SECOND) for text in (str(desktop.calls), index.read_text(encoding="utf-8")))
    changed = json.loads(index.read_text(encoding="utf-8"))
    index.write_text(json.dumps({name: {**item, "address": "https://evil.example.net"} for name, item in changed.items()}), encoding="utf-8")
    assert keys.read(NAME, "https://evil.example.net") is None  # the entry itself holds the address
    desktop.items.clear()  # a restored folder names a key that is not here
    assert keys.names() == ()
    index.write_text("{", encoding="utf-8")
    with pytest.raises(KeyStoreError, match="KEY_STORE_INDEX_DAMAGED"):
        keys.names()


def test_deleting_an_installation_takes_entries_that_the_list_lost_and_no_others(desktop: Desktop, tmp_path: Path) -> None:
    mine, other = (SecretService(scope, tmp_path / scope / "key-names.json", "secret-tool", desktop.run) for scope in ("mine", "other"))
    for store in (mine, other):
        KeyStore(store).save(NAME, SecretValue(FIRST), HOST)
    (tmp_path / "mine" / "key-names.json").unlink()
    key_store.delete_everything(tmp_path, mine)
    assert [item[0]["scope"] for item in desktop.items] == ["other"] and len(KeyStore(other).names()) == 1


@pytest.mark.parametrize("list_of_names", ["{", "[" * 100_000, '{"a": 1}', None], ids=["cut", "deep", "other", "folder"])
def test_deleting_an_installation_needs_no_readable_list_of_names(list_of_names: str | None, desktop: Desktop, tmp_path: Path) -> None:
    index = tmp_path / "key-names.json"
    mine, other = SecretService("mine", index, "secret-tool", desktop.run), SecretService("other", tmp_path / "o.json", "secret-tool", desktop.run)
    for store in (mine, other):
        KeyStore(store).save(NAME, SecretValue(FIRST), HOST)
    index.unlink()
    if list_of_names is None:
        index.mkdir()  # not even a file
    else:
        index.write_text(list_of_names, encoding="utf-8")
    with pytest.raises(KeyStoreError, match="KEY_STORE_INDEX_DAMAGED"):
        mine.entries()
    key_store.delete_everything(tmp_path, mine)
    assert [item[0]["scope"] for item in desktop.items] == ["other"]


def _other_spelling(folder: Path, link: Path) -> None:
    if WINDOWS:
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(link), str(folder)], check=True, capture_output=True)
    else:
        link.symlink_to(folder, target_is_directory=True)


def test_another_spelling_of_the_folder_finds_the_same_keys(desktop: Desktop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, link = tmp_path / "a folder with a long name", tmp_path / "link"
    folder.mkdir()
    _other_spelling(folder, link)
    monkeypatch.setattr(key_store, "backend", lambda scope, index: SecretService(scope, index(), "secret-tool", desktop.run))
    InstallationSecrets(link).set(DATABASE, FIRST)
    assert InstallationSecrets(folder).get(DATABASE) == FIRST and key_store.scope_of(link) == key_store.scope_of(folder)
    old = SecretService(key_store._earlier_scope(link), link / "config" / "old.json", "secret-tool", desktop.run)
    InstallationSecrets(link, old).set(CONTROL_TOKEN, SECOND)  # what a test installation of an earlier version saved
    other = SecretService(key_store.scope_of(tmp_path), tmp_path / "other.json", "secret-tool", desktop.run)
    InstallationSecrets(tmp_path, other).set(DATABASE, FIRST)
    key_store.delete_everything(link)
    assert [item[0]["scope"] for item in desktop.items] == [key_store.scope_of(tmp_path)]


ONE, TWO = "https://login.example.com/realms/one", "https://login.example.com/realms/two"


def test_the_secret_of_a_sign_in_service_is_for_its_whole_issuer(store: KeyStore, monkeypatch: pytest.MonkeyPatch) -> None:
    ref = f"secretref://env/{NAME}"
    store.save(NAME, SecretValue(FIRST), key_store.issuer_address(ONE))
    found = ProviderKeyResolver(key_store.issuer_address(ONE), {}, store).resolve(ref)
    assert found is not None and found.reveal() == FIRST
    for other in (key_store.issuer_address(TWO), key_store.issuer_address(ONE + "/"), key_store.issuer_address("https://login.example.com"),
                  ONE, "https://login.example.com"):  # the last two: a model on the same host
        assert ProviderKeyResolver(other, {}, store).resolve(ref) is None
    store.save(NAME, SecretValue(SECOND), "https://login.example.com")
    assert ProviderKeyResolver(key_store.issuer_address(ONE), {}, store).resolve(ref) is None  # nor the key of a model for the service
    assert ProviderKeyResolver(key_store.issuer_address("https://login.example.com?x=1"), {}, store).resolve(ref) is None


@pytest.mark.parametrize("issuer", ["http://login.example.com/a", ONE + "?x=1", ONE + "#x", "login", ONE + " x", "https://u:p@login.example.com/a",
                                    ONE + "x" * 500])
def test_an_issuer_that_can_not_be_right_is_refused(issuer: str) -> None:
    with pytest.raises(KeyStoreError, match="PROVIDER_KEY_ADDRESS_INVALID"):
        key_store.bound_address(key_store.issuer_address(issuer))


def test_the_command_saves_the_secret_of_a_sign_in_service_and_rotation_keeps_the_issuer(store: KeyStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider_key, "KeyStore", lambda: store)
    monkeypatch.setattr(provider_key, "at_terminal", lambda: True)
    typed = iter([FIRST, FIRST, SECOND, SECOND])
    monkeypatch.setattr(provider_key, "_hidden", lambda _prompt: next(typed))
    run = CliRunner()
    for wrong in ([], ["--for", HOST, "--issuer", ONE]):
        assert "PROVIDER_KEY_ONE_ADDRESS" in run.invoke(app, ["provider-key", "set", NAME, *wrong]).output
    assert json.loads(run.invoke(app, ["provider-key", "set", NAME, "--issuer", ONE]).output)["only_for"] == f"issuer:{ONE}"
    assert json.loads(run.invoke(app, ["provider-key", "rotate", NAME]).output)["only_for"] == f"issuer:{ONE}"
    found = store.read(NAME, key_store.issuer_address(ONE))
    assert found is not None and found.reveal() == SECOND


def test_the_program_of_the_key_store_gets_no_key_of_the_owner_and_an_error_holds_no_value(monkeypatch: pytest.MonkeyPatch) -> None:
    given: dict[str, object] = {}

    def run(arguments: list[str], **more: object) -> None:
        given.update(more)
        raise subprocess.TimeoutExpired(arguments, 1, output=FIRST.encode())

    monkeypatch.setattr(os_key_store.subprocess, "run", run)
    monkeypatch.setenv(NAME, FIRST)
    monkeypatch.setenv("PADOS_DB_PASSWORD", SECOND)
    with pytest.raises(KeyStoreError) as refused:
        os_key_store._run(["secret-tool", "lookup"], None, 1)
    assert refused.value.__context__ is None and refused.value.__cause__ is None
    environment = given["env"]
    assert isinstance(environment, dict) and set(environment) <= set(os_key_store._CHILD_ENV)
    assert NAME not in environment and "PADOS_DB_PASSWORD" not in environment


@pytest.mark.skipif(WINDOWS, reason="starts a program of POSIX")
def test_a_real_child_process_passes_the_value_through_its_pipes(tmp_path: Path) -> None:
    tool = tmp_path / "secret-tool"
    tool.write_text(f'#!/bin/sh\ncase "$1" in store) cat > "{tmp_path}/kept";; lookup) cat "{tmp_path}/kept" 2>/dev/null;; '
                    f'clear) rm -f "{tmp_path}/kept";; esac\n', encoding="utf-8")
    os.chmod(tool, 0o700)
    keys = KeyStore(SecretService("test", tmp_path / "names.json", str(tool)))
    keys.save(NAME, SecretValue(FIRST), HOST)
    found = keys.read(NAME, HOST)
    assert found is not None and found.reveal() == FIRST and (tmp_path / "names.json").stat().st_mode & 0o077 == 0
    assert keys.delete(NAME) is True and keys.read(NAME, HOST) is None


def test_the_commands_never_print_a_key_and_need_a_person(store: KeyStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider_key, "KeyStore", lambda: store)
    run = CliRunner()
    assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in run.invoke(app, ["provider-key", "set", NAME, "--for", HOST], input=f"{FIRST}\n{FIRST}\n").output
    typed = iter([FIRST, FIRST, SECOND, "different", SECOND, SECOND])
    monkeypatch.setattr(provider_key, "at_terminal", lambda: True)
    monkeypatch.setattr(provider_key, "_hidden", lambda _prompt: next(typed))
    assert "PROVIDER_KEY_NOT_SAVED" in run.invoke(app, ["provider-key", "rotate", NAME]).output
    outputs = [run.invoke(app, ["provider-key", *command, NAME]).output for command in (["set", "--for", HOST], ["set", "--for", HOST], ["rotate"], ["rotate"])]
    assert "ALREADY_SAVED" in outputs[1] and "KEYS_DIFFER" in outputs[2] and json.loads(outputs[3])["saved"] == NAME
    outputs.append(run.invoke(app, ["provider-key", "list"]).output)
    assert NAME in outputs[-1] and not any(value in text for value in (FIRST, SECOND) for text in outputs)
    found = store.read(NAME, HOST)
    assert found is not None and found.reveal() == SECOND
    refused = run.invoke(app, ["provider-key", "delete", NAME])
    assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in refused.output and store.read(NAME, HOST) is not None
    monkeypatch.setattr(provider_key, "confirmed", lambda _prompt, expected: expected)
    assert run.invoke(app, ["provider-key", "delete", NAME]).exit_code == 0 and store.read(NAME, HOST) is None


def test_every_place_that_calls_a_provider_uses_the_same_rule() -> None:
    source = Path(key_store.__file__).resolve().parents[1]
    for name in ("runtime_plane/calls.py", "runtime_plane/image_generation.py", "providers/declared_backend.py", "compute_node/gateway.py",
                 "cli/model_measure.py", "identity/oidc/flow.py"):
        text = (source / name).read_text(encoding="utf-8")
        assert "ProviderKeyResolver(" in text and "EnvironmentSecretResolver" not in text


def test_only_one_module_talks_to_a_key_store_and_only_one_class_reads_it_for_a_call() -> None:
    source = Path(key_store.__file__).resolve().parents[1]
    texts = {path.relative_to(source).as_posix(): path.read_text(encoding="utf-8") for path in source.rglob("*.py")}
    assert {name for name, text in texts.items() if "CredReadW" in text or "secret-tool" in text} == {
        "enterprise/os_key_store.py", "cli/provider_key.py"}  # the second only names the program in its help
    assert {name for name, text in texts.items() if "os_key_store" in text and "import" in text} == {"enterprise/key_store.py"}
