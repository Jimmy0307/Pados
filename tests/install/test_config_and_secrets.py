# SPDX-License-Identifier: AGPL-3.0-only
"""Settings that commands change, the control token in the key store, and ``pados secret``."""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from pados.control.security import token_hash
from pados.enterprise import key_store
from pados.enterprise.key_store import DATABASE, InstallationSecrets, KeyStoreError
from pados.install import control_token, database, envfile
from pados.install.config_edit import changed_text, update_config
from pados.install.envfile import ConfigFileError
from pados.install.secrets_cli import secret_app
from tests.install.memory_keys import use_memory

KEY = "value-that-must-not-leak-0123"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "pados.env").write_text("# mine\nPADOS_ENV=local\nPADOS_DB_PORT=5432\n", encoding="utf-8")
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "config" / "pados.env"))
    use_memory(monkeypatch)
    return tmp_path


def _text(home: Path) -> str:
    return (home / "config" / "pados.env").read_text(encoding="utf-8")


def test_only_the_named_settings_change(home: Path) -> None:
    before = update_config(home, {"PADOS_DB_PORT": "5433", "PADOS_ENV": None, "PADOS_NEW": "x y"}, keep_copy=True)
    assert before == {"PADOS_DB_PORT": "5432", "PADOS_ENV": "local", "PADOS_NEW": None}
    assert _text(home) == "# mine\nPADOS_DB_PORT=5433\nPADOS_NEW=x y\n"
    (copy,) = (home / "config").glob("pados.env.before-*")
    assert "5432" in copy.read_text(encoding="utf-8")
    update_config(home, before)
    assert envfile.read_config(home / "config" / "pados.env") == {"PADOS_ENV": "local", "PADOS_DB_PORT": "5432"}


@pytest.mark.parametrize("changes", [{"A": "x\nPADOS_ENV=evil"}, {"A": "Bearer abcdefghijklmnop"}, {"PADOS_DB_PASSWORD": "x"},
                                     {"not a key": "x"}, {"A": " x"}, {"A": '"x"'}])
def test_a_value_that_is_a_secret_or_another_line_is_refused(home: Path, changes: dict[str, str]) -> None:
    before = _text(home)
    with pytest.raises(ConfigFileError):
        update_config(home, changes)
    assert _text(home) == before


def test_a_file_with_windows_line_ends_stays_readable() -> None:
    assert changed_text("A=1\r\nB=2\r\n", {"B": "3"}) == "A=1\nB=3\n"


def test_for_the_private_server_the_file_wins_over_the_environment(home: Path) -> None:
    InstallationSecrets(home).set(DATABASE, KEY)
    environ = {"PADOS_HOME": str(home), "PADOS_DB_PORT": "1", "PADOS_DB_PASSWORD": "other", "PADOS_LOG_LEVEL": "DEBUG"}
    values = {"PADOS_DB_PORT": "5433", "PADOS_DB_PASSWORD_REF": envfile.OS_STORE_REF, "PADOS_LOG_LEVEL": "INFO"}
    managed = dict(environ)
    envfile.apply_config({**values, "PADOS_DB_MANAGED": "true"}, managed)
    assert (managed["PADOS_DB_PORT"], managed["PADOS_DB_PASSWORD"], managed["PADOS_LOG_LEVEL"]) == ("5433", KEY, "DEBUG")
    own = dict(environ)
    envfile.apply_config(values, own)
    assert own["PADOS_DB_PORT"] == "1"  # the owner's own server: the environment keeps the last word


def test_rotating_the_control_token_moves_it_out_of_the_file(home: Path) -> None:
    old = home / "config" / "control.token"
    old.write_text("old\n", encoding="utf-8")
    assert control_token.read(home) == "old"
    control_token.rotate(home)
    new = control_token.read(home)
    assert new and new != "old" and not old.exists()
    assert f"PADOS_CONTROL_API_TOKEN_HASH={token_hash(new)}\n" in _text(home) and new not in _text(home)


def _no_store(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def closed(*_scope: object) -> None:
        raise KeyStoreError(code)

    monkeypatch.setattr(key_store, "backend", closed)


@pytest.mark.parametrize("code", ["KEY_STORE_NO_SECRET_SERVICE", "KEY_STORE_NOT_ON_THIS_SYSTEM"])
def test_a_system_without_a_key_store_keeps_the_control_token_in_its_file(home: Path, code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_store(code, monkeypatch)
    assert control_token.read(home) is None and control_token.rotate(home) == control_token.FILE_KIND
    new = control_token.read(home)
    assert new and (home / "config" / "control.token").read_text(encoding="utf-8").strip() == new
    assert f"PADOS_CONTROL_API_TOKEN_HASH={token_hash(new)}\n" in _text(home) and not list((home / "config").glob("*.tmp"))
    if os.name != "nt":
        assert (home / "config" / "control.token").stat().st_mode & 0o077 == 0


def test_a_key_store_that_fails_is_not_taken_for_none(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _text(home)
    _no_store("KEY_STORE_NOT_AVAILABLE", monkeypatch)
    for action in (control_token.read, control_token.rotate):
        with pytest.raises(KeyStoreError):
            action(home)
    assert _text(home) == before and not (home / "config" / "control.token").exists()


def _fits(home: Path) -> bool:
    kept = control_token.read(home)
    return kept is not None and envfile.read_config(home / "config" / "pados.env")[control_token.HASH_KEY] == token_hash(kept)


def _serve(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As ``pados up`` starts the server, up to the moment when it would listen."""
    from pados.install import cli, serve

    monkeypatch.setattr(serve, "run", lambda *_: None)
    with patch.dict(os.environ):  # the server takes its settings into its environment, and that is this process here
        assert cli.main(["serve", "--instance-id", "x", "--home", str(home)]) == 0


@pytest.mark.parametrize("killed_at", ["update_config", "unlink"])
@pytest.mark.parametrize("old_file", [False, True])
def test_a_rotation_that_was_killed_is_finished_by_the_next_start(home: Path, killed_at: str, old_file: bool,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    control_token.rotate(home)
    if old_file:
        first = control_token.read(home)
        (home / "config" / "control.token").write_text(f"{first}\n", encoding="utf-8")
    monkeypatch.delenv(control_token.HASH_KEY, raising=False)

    def killed(*_args: object, **_more: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as change:
        if killed_at == "unlink":
            change.setattr(Path, "unlink", killed)
        else:
            change.setattr(control_token, "update_config", killed)
        with pytest.raises(KeyboardInterrupt):
            control_token.rotate(home)
    _serve(home, monkeypatch)
    assert _fits(home)


def test_a_damaged_token_file_does_not_stop_the_server(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(control_token.HASH_KEY, raising=False)
    control_token.rotate(home)
    (home / "config" / "control.token").write_bytes("token".encode("utf-16"))
    _serve(home, monkeypatch)
    assert _fits(home)


def test_a_start_leaves_a_token_that_fits_and_one_that_others_keep(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(control_token.HASH_KEY, raising=False)
    control_token.rotate(home)
    before = control_token.read(home), _text(home)
    _serve(home, monkeypatch)
    assert (control_token.read(home), _text(home)) == before
    update_config(home, {control_token.HASH_KEY: "AB" * 32})
    monkeypatch.setenv(control_token.HASH_KEY, "AB" * 32)  # the environment is stronger than the file, so the file is not the cause
    assert control_token.heal(home) is False
    InstallationSecrets(home).remove(key_store.CONTROL_TOKEN)
    monkeypatch.delenv(control_token.HASH_KEY)
    assert control_token.heal(home) is False and "AB" * 32 in _text(home), "the owner keeps the token elsewhere"
    _no_store("KEY_STORE_NOT_AVAILABLE", monkeypatch)
    assert control_token.heal(home) is False, "a start does not fail because of it"


def test_the_password_of_an_own_server_is_stored_and_never_shown(home: Path) -> None:
    done = CliRunner().invoke(secret_app, ["set", "database", "--stdin"], input=f"{KEY}\n")
    assert done.exit_code == 0 and KEY not in done.output and envfile.OS_STORE_REF in done.output
    assert InstallationSecrets(home).get(DATABASE) == KEY


@pytest.mark.parametrize(("arguments", "code"), [
    (["set", "MY_KEY", "--stdin"], "pados provider-key set"), (["set", "database"], "TERMINAL_REQUIRED"),
    (["set", "control-token", "--stdin"], "GENERATED_SECRET_USE_ROTATE"), (["rotate", "MY_KEY"], "pados provider-key rotate"),
    (["rotate", "MY_KEY"], "ONLY_GENERATED_SECRETS_ROTATE"), (["rotate", "database"], "DATABASE_NOT_MANAGED"),
    (["show-control-token"], "TERMINAL_REQUIRED")])
def test_what_secret_commands_refuse(home: Path, arguments: list[str], code: str) -> None:
    done = CliRunner().invoke(secret_app, arguments, input="x\n")
    assert done.exit_code == 1 and code in done.output


class _Answer:
    def __init__(self, row: tuple[bool | None, bool | None, bool]) -> None:
        self._row = row

    def one(self) -> tuple[bool | None, bool | None, bool]:
        return self._row


@pytest.mark.parametrize(("row", "state", "expected"), [
    ((None, None, True), "DATABASE_MISSING", "PGVECTOR_MISSING"), ((None, None, True), "UNINITIALIZED", "PGVECTOR_MISSING"),
    ((False, False, False), "UNINITIALIZED", "PGVECTOR_NOT_ENABLED"), ((False, True, False), "UNINITIALIZED", None),
    ((True, False, False), "UNINITIALIZED", None), ((False, False, True), "UNINITIALIZED", None)])
def test_a_server_without_pgvector_is_named(row: tuple[bool | None, bool | None, bool], state: str, expected: str | None,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext
    from types import SimpleNamespace

    from pados.config import Settings

    connection = SimpleNamespace(execute=lambda statement: _Answer(row))
    engine = SimpleNamespace(connect=lambda: nullcontext(connection), dispose=lambda: None)
    monkeypatch.setattr("pados.db.get_engine", lambda settings: engine)
    status = database.LaneStatus("operational", "pados_x", "r", database.LaneState(state))
    assert database._vector_problem(Settings(_env_file=None), [status]) == expected


def test_an_existing_database_is_not_asked_again() -> None:
    from pados.config import Settings

    current = database.LaneStatus("operational", "pados_x", "r", database.LaneState.UPGRADE_AVAILABLE)
    assert database._vector_problem(Settings(_env_file=None), [current]) is None


def test_secrets_of_a_checkout_are_nowhere(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PADOS_CONFIG_FILE")
    done = CliRunner().invoke(secret_app, ["rotate", "control-token"])
    assert done.exit_code == 1 and "INSTALLATION_REQUIRED" in done.output
