"""``pados restore --activate``: only the restored places change, the old file stays, and no permission moves."""
import argparse
from pathlib import Path
from typing import Any

import pytest

from pados.install import activation, backup_cli
from pados.install.backup_errors import BackupError
from pados.install.envfile import CONFIG_FILE_KEY, parse_env_text

OLD = ("# mine\nPADOS_DB_NAME=pados\nPADOS_API_PORT=8099\n# PADOS_ARTIFACT_ROOT=/comment\n"
       "PADOS_DB_PASSWORD_REF=secretref://env/PADOS_DB_PASSWORD\n")
NEW = {"PADOS_DB_NAME": "pados_moved", "PADOS_ARTIFACT_ROOT": "C:\\new place\\artifacts"}


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "pados.env"
    path.write_text(OLD, encoding="utf-8")
    return path


def test_only_the_restored_places_change_and_the_old_file_stays(config: Path) -> None:
    result = activation.activate(config, "moved", NEW)
    text = config.read_text(encoding="utf-8")
    assert parse_env_text(text) == {**parse_env_text(OLD), **NEW}
    assert "# mine" in text and "# PADOS_ARTIFACT_ROOT=/comment" in text
    assert Path(result["previous_config"]).read_text(encoding="utf-8") == OLD
    assert not config.with_name("pados.env.new").exists()


def test_the_checklist_names_what_a_person_has_to_do_again(config: Path) -> None:
    steps = {item["step"]: item for item in activation.activate(config, "moved", NEW)["checklist"]}
    assert {"PAIRING", "MODELS", "DEVICES", "API_KEYS", "OLD_COMPUTER"} <= steps.keys()
    assert "secretref://env/PADOS_DB_PASSWORD" in steps["DATABASE_PASSWORD"]["text"]


@pytest.mark.parametrize("value", ["a\nPADOS_API_HOST=0.0.0.0", " a", "'a'", "sk-ant-api03-" + "a" * 40])
def test_a_value_that_is_not_one_plain_line_is_refused(config: Path, value: str) -> None:
    with pytest.raises(BackupError, match="ACTIVATE_VALUE_REFUSED"):
        activation.activate(config, "moved", {"PADOS_DB_NAME": value})
    assert config.read_text(encoding="utf-8") == OLD


def _arguments(tmp_path: Path, **changes: Any) -> argparse.Namespace:
    return argparse.Namespace(**{"activate": True, "from_environment": False, "suffix": "moved", "source": str(tmp_path),
                                 "files_to": str(tmp_path / "new"), "pg_bin": None, **changes})


def test_what_would_stop_the_switch_is_found_before_anything_is_restored(
        config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_FILE_KEY, str(config))
    monkeypatch.setattr(backup_cli, "refuse_while_running", lambda _settings: None)
    monkeypatch.setattr(backup_cli, "_restore", lambda *_: pytest.fail("nothing may be restored"))
    with pytest.raises(BackupError, match="ACTIVATE_NEEDS_AN_INSTALLATION"):
        backup_cli.run_restore(_arguments(tmp_path, from_environment=True), lambda _: None)  # type: ignore[arg-type,return-value]
    activation.kept_copy(config, "moved").write_text("earlier", encoding="utf-8")
    with pytest.raises(BackupError, match="ACTIVATE_COPY_EXISTS"):
        backup_cli.run_restore(_arguments(tmp_path), lambda _: None)  # type: ignore[arg-type,return-value]
    config.unlink()
    with pytest.raises(BackupError, match="ACTIVATE_CONFIG_NOT_USABLE"):
        backup_cli.run_restore(_arguments(tmp_path), lambda _: None)  # type: ignore[arg-type,return-value]


def test_restored_data_that_could_not_be_switched_to_is_still_reported(
        config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_FILE_KEY, str(config))
    monkeypatch.setattr(backup_cli, "refuse_while_running", lambda _settings: None)
    monkeypatch.setattr(backup_cli, "_restore", lambda *_: {"status": "RESTORED", "settings": {"PADOS_DB_NAME": "a\nb"}})
    result = backup_cli.run_restore(_arguments(tmp_path), lambda _: None)  # type: ignore[arg-type,return-value]
    assert result["status"] == "RESTORED"
    assert result["activation"] == {"status": "NOT_ACTIVATED", "code": "ACTIVATE_VALUE_REFUSED"}
