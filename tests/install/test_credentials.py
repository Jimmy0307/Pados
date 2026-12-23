# SPDX-License-Identifier: AGPL-3.0-only
"""The credential store of an installation: one interface over three places, and no value anywhere else."""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

from pados.enterprise.secrets import EnvironmentSecretResolver
from pados.install import credentials
from pados.install.credentials import CredentialError, FileStore, LibsecretStore

VALUE = "value-that-must-not-leak-0123"


class FakeSecretTool:
    """What ``secret-tool`` does, and a record of every command line."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, ...], bytes] = {}
        self.lines: list[list[str]] = []

    def __call__(self, arguments: list[str], given: bytes | None) -> tuple[int, bytes]:
        self.lines.append(arguments)
        action, rest = arguments[1], tuple(item for item in arguments[2:] if not item.startswith("--label"))
        if action == "store":
            assert given is not None
            self.items[rest] = given
            return 0, b""
        if action == "lookup":
            return (0, self.items[rest]) if rest in self.items else (1, b"")
        return (0 if self.items.pop(rest, None) else 1), b""


@pytest.fixture(params=["file", "libsecret", "system"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> object:
    if request.param == "file":
        yield credentials.file_store(tmp_path)
    elif request.param == "libsecret":
        yield LibsecretStore(tmp_path, "secret-tool", FakeSecretTool())
    elif sys.platform == "win32":
        real = credentials.store_for(tmp_path / uuid.uuid4().hex)  # its own entries: nobody else has this home
        yield real
        for name in real.names():
            real.remove(name)
    else:
        pytest.skip("the Windows Credential Manager exists on Windows only")


def test_set_replace_list_and_remove(store: credentials.CredentialStore) -> None:
    assert store.get("database") is None and store.names() == ()
    store.set("database", VALUE)
    store.set("env/OPENAI_API_KEY", "schlüssel 金鑰")
    store.set("database", VALUE + "-2")
    assert store.get("database") == VALUE + "-2"
    assert store.get("env/OPENAI_API_KEY") == "schlüssel 金鑰"
    assert store.names() == ("database", "env/OPENAI_API_KEY")
    assert store.remove("database") is True and store.remove("database") is False
    assert store.names() == ("env/OPENAI_API_KEY",)


@pytest.mark.parametrize("name", ["", "../x", "env/lower", "Database", "a" * 60, "env/A/B", "x\ny"])
def test_a_name_that_is_not_ours_is_refused(store: credentials.CredentialStore, name: str) -> None:
    with pytest.raises(CredentialError, match="CREDENTIAL_NAME_INVALID"):
        store.set(name, VALUE)


@pytest.mark.parametrize("value", ["", "a\nb", "x" * 2561])
def test_a_value_that_cannot_be_kept_is_refused_without_showing_it(store: credentials.CredentialStore, value: str) -> None:
    with pytest.raises(CredentialError) as refused:
        store.set("database", value)
    assert str(refused.value) == "CREDENTIAL_VALUE_INVALID"


def test_the_value_is_never_on_a_command_line(tmp_path: Path) -> None:
    tool = FakeSecretTool()
    LibsecretStore(tmp_path, "secret-tool", tool).set("database", VALUE)
    assert VALUE not in repr(tool.lines)
    assert VALUE not in (tmp_path / "config" / "credential-names").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_files_are_owner_only(tmp_path: Path) -> None:
    FileStore(tmp_path / "c").set("database", VALUE)
    assert (tmp_path / "c").stat().st_mode & 0o077 == 0 and (tmp_path / "c" / "database").stat().st_mode & 0o077 == 0


def test_two_homes_never_share_an_entry(tmp_path: Path) -> None:
    assert credentials.home_id(tmp_path / "a") != credentials.home_id(tmp_path / "b")


def test_a_stored_key_is_used_when_the_variable_is_not_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = credentials.file_store(tmp_path)
    kept.set("env/MY_PROVIDER_KEY", VALUE)
    monkeypatch.setattr(credentials, "store_for", lambda home: kept)
    monkeypatch.delenv("MY_PROVIDER_KEY", raising=False)
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    ref = "secretref://env/MY_PROVIDER_KEY"
    monkeypatch.delenv("PADOS_CONFIG_FILE", raising=False)
    assert EnvironmentSecretResolver().resolve(ref) is None  # a checkout reads the environment only
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "pados.env"))
    found = EnvironmentSecretResolver().resolve(ref)
    assert found is not None and found.reveal() == VALUE and VALUE not in repr(found)
    monkeypatch.setenv("MY_PROVIDER_KEY", "from-the-environment")
    chosen = EnvironmentSecretResolver().resolve(ref)
    assert chosen is not None and chosen.reveal() == "from-the-environment"
    assert EnvironmentSecretResolver({}).resolve(ref) is None  # an explicit mapping is the whole truth
