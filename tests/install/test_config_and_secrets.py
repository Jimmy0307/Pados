# SPDX-License-Identifier: AGPL-3.0-only
"""Settings that commands change, the control token in the credential store, and ``pados secret``."""
from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.control.security import token_hash
from pados.install import control_token, credentials, database, envfile
from pados.install.config_edit import changed_text, update_config
from pados.install.credentials import FileStore
from pados.install.envfile import ConfigFileError
from pados.install.secrets_cli import secret_app

KEY = "value-that-must-not-leak-0123"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "pados.env").write_text("# mine\nPADOS_ENV=local\nPADOS_DB_PORT=5432\n", encoding="utf-8")
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "config" / "pados.env"))
    kept = credentials.file_store(tmp_path)
    monkeypatch.setattr(credentials, "store_for", lambda _: kept)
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
    credentials.store_for(home).set(credentials.DATABASE, KEY)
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


def test_secret_commands_never_show_a_value(home: Path) -> None:
    run = CliRunner()
    done = run.invoke(secret_app, ["set", "MY_PROVIDER_KEY", "--stdin"], input=f"{KEY}\n")
    assert done.exit_code == 0 and KEY not in done.output
    listed = run.invoke(secret_app, ["list", "--json"])
    assert '"MY_PROVIDER_KEY"' in listed.output and KEY not in listed.output
    assert credentials.stored_environment_value("MY_PROVIDER_KEY") == KEY
    assert run.invoke(secret_app, ["remove", "MY_PROVIDER_KEY"]).exit_code == 0
    assert credentials.stored_environment_value("MY_PROVIDER_KEY") is None


@pytest.mark.parametrize(("arguments", "code"), [
    (["set", "PADOS_DB_PASSWORD", "--stdin"], "CREDENTIAL_NAME_RESERVED"), (["set", "bad name", "--stdin"], "CREDENTIAL_NAME_INVALID"),
    (["set", "control-token", "--stdin"], "GENERATED_SECRET_USE_ROTATE"), (["set", "MY_KEY"], "TERMINAL_REQUIRED"),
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


def test_the_file_store_is_an_owner_directory(home: Path) -> None:
    assert isinstance(credentials.store_for(home), FileStore)
