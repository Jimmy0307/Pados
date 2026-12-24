# SPDX-License-Identifier: AGPL-3.0-only
"""Provider keys in the Windows Credential Manager. The round trip uses the real store, under a prefix of its own."""
from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from typer.testing import CliRunner

from pados.cli import provider_key
from pados.cli.main import app
from pados.enterprise import key_store
from pados.enterprise.key_store import KeyStore, KeyStoreError, ProviderKeyResolver
from pados.enterprise.secrets import SecretValue

WINDOWS = sys.platform == "win32"
needs_store = pytest.mark.skipif(not WINDOWS, reason="Windows Credential Manager")
HOST = "https://api.example.com"
NAME, FIRST, SECOND = "EXAMPLE_API_KEY", "synthetic-key-one", "synthetic-key-two"


@pytest.fixture(autouse=True)
def no_key_store() -> None:
    """These tests use the real store under a prefix of their own (``tests/conftest.py`` closes it for all others)."""


@pytest.fixture
def store() -> Iterator[KeyStore]:
    made = KeyStore(prefix=f"PADOS-test/{uuid4().hex}/")
    yield made
    for item in made.names() if WINDOWS else ():
        made.delete(item.name)


@needs_store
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


@needs_store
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


@needs_store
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


def test_elsewhere_it_is_refused_and_the_environment_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(key_store.sys, "platform", "linux")
    with pytest.raises(KeyStoreError, match="KEY_STORE_NOT_ON_THIS_SYSTEM"):
        KeyStore().names()
    assert ProviderKeyResolver(HOST, {}).resolve(f"secretref://env/{NAME}") is None
    assert ProviderKeyResolver(HOST, {NAME: "x"}).resolve(f"secretref://env/{NAME}") is not None
    done = CliRunner().invoke(app, ["provider-key", "set", NAME, "--for", HOST])
    assert done.exit_code == 1 and "KEY_STORE_NOT_ON_THIS_SYSTEM" in done.output and "environment variable" in done.output


@needs_store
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
    for name in ("runtime_plane/calls.py", "providers/declared_backend.py", "compute_node/gateway.py", "cli/model_measure.py"):
        text = (source / name).read_text(encoding="utf-8")
        assert "ProviderKeyResolver(" in text and "EnvironmentSecretResolver" not in text
