"""``pados restore --activate``: only the restored places change, the old file stays, it can be undone, and no permission moves."""
import argparse
from pathlib import Path
from typing import Any

import pytest

from pados.install import activation, backup_cli
from pados.install.backup_errors import BackupError
from pados.install.envfile import ConfigFileError, parse_env_text
from pados.install.home import config_file
from pados.install.move_checklist import checklist

OLD = ("# mine\nPADOS_DB_NAME=pados\nPADOS_API_PORT=8099\n# PADOS_ARTIFACT_ROOT=/comment\n"
       "PADOS_DB_PASSWORD_REF=secretref://env/PADOS_DB_PASSWORD\n")
NEW: dict[str, str | None] = {"PADOS_DB_NAME": "pados_moved", "PADOS_ARTIFACT_ROOT": "C:\\new place\\artifacts"}


@pytest.fixture
def home(tmp_path: Path) -> Path:
    config_file(tmp_path).parent.mkdir(parents=True)
    config_file(tmp_path).write_text(OLD, encoding="utf-8")
    return tmp_path


def _text(home: Path) -> str:
    return config_file(home).read_text(encoding="utf-8")


def test_only_the_restored_places_change_and_the_old_file_stays(home: Path) -> None:
    activation.activate(home, NEW)
    assert parse_env_text(_text(home)) == {**parse_env_text(OLD), **NEW}
    assert "# mine" in _text(home) and "# PADOS_ARTIFACT_ROOT=/comment" in _text(home)
    [kept] = (home / "config").glob("pados.env.before-*")
    assert kept.read_text(encoding="utf-8") == OLD
    assert not list((home / "config").glob("*.tmp"))


def test_it_can_be_undone_and_done_again(home: Path) -> None:
    activation.activate(home, NEW)
    assert activation.switch_back(home)["status"] == "SWITCHED_BACK"
    assert parse_env_text(_text(home)) == parse_env_text(OLD)
    activation.switch_back(home)
    assert parse_env_text(_text(home))["PADOS_DB_NAME"] == "pados_moved"


@pytest.mark.parametrize("value", ["a\nPADOS_API_HOST=0.0.0.0", " a", "'a'", "sk-ant-api03-" + "a" * 40])
def test_a_value_that_is_not_one_plain_line_is_refused(home: Path, value: str) -> None:
    with pytest.raises(ConfigFileError, match="CONFIG_VALUE_REFUSED"):
        activation.activate(home, {"PADOS_DB_NAME": value})
    assert _text(home) == OLD


def test_the_checklist_names_what_a_person_has_to_do_again() -> None:
    steps = {item["step"]: item for item in checklist(parse_env_text(OLD))}
    assert {"PAIRING", "MODELS", "DEVICES", "DEVICES_HERE", "API_KEYS", "OLD_COMPUTER"} <= steps.keys()
    assert "secretref://env/PADOS_DB_PASSWORD" in steps["DATABASE_PASSWORD"]["text"]
    assert steps["DEVICES"]["command"] == "pados node rotate"  # `node code` shows the code that the old computer has


def _arguments(home: Path, **changes: Any) -> argparse.Namespace:
    return argparse.Namespace(**{"activate": True, "switch_back": False, "original": False, "from_environment": False,
                                 "suffix": None, "source": str(home), "files_to": None, "pg_bin": None, **changes})


def test_the_command_restores_switches_and_says_what_is_left(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setattr(backup_cli, "refuse_while_running", lambda _settings: None)
    monkeypatch.setattr(backup_cli, "_restore", lambda *_: {"status": "RESTORED", "databases": {}, "settings": NEW})
    monkeypatch.setattr(activation, "prepare", lambda *_: "CURRENT")
    result = backup_cli.run_restore(_arguments(home), lambda _: None)  # type: ignore[arg-type,return-value]
    assert result["status"] == "ACTIVATED" and result["schema"] == "CURRENT" and result["checklist"]
    back = backup_cli.run_restore(_arguments(home, activate=False, switch_back=True), lambda _: None)  # type: ignore[arg-type,return-value]
    assert back["status"] == "SWITCHED_BACK" and parse_env_text(_text(home)) == parse_env_text(OLD)


@pytest.mark.parametrize(("changes", "code"), [({"from_environment": True}, "INSTALLATION_REQUIRED"),
                                               ({"activate": False}, "RESTORE_TARGETS_REQUIRED"),
                                               ({"activate": False, "switch_back": True}, "NOTHING_TO_SWITCH_BACK")])
def test_what_cannot_work_is_refused_before_anything_is_restored(home: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 changes: dict[str, bool], code: str) -> None:
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setattr(backup_cli, "refuse_while_running", lambda _settings: None)
    monkeypatch.setattr(backup_cli, "_restore", lambda *_: pytest.fail("nothing may be restored"))
    with pytest.raises(BackupError, match=code):
        backup_cli.run_restore(_arguments(home, **changes), lambda _: None)  # type: ignore[arg-type,return-value]
    assert _text(home) == OLD
