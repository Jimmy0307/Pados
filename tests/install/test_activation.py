"""``pados restore --activate``: only the restored places change, the old file stays, it can be undone, and no permission moves."""
import argparse
import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.install import activation, backup, backup_cli, backup_places, backup_targets, config_edit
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


def _failing_on(name: str) -> Any:
    def write(path: Path, text: str) -> None:
        if path.name == name:
            raise OSError("disk full")
        config_edit_write(path, text)

    config_edit_write = config_edit.write_text
    return write


@pytest.mark.parametrize("name", ["pados.env", activation.RECORD])
def test_a_write_that_fails_changes_nothing_and_keeps_the_way_back(home: Path, monkeypatch: pytest.MonkeyPatch,
                                                                   name: str) -> None:
    activation.activate(home, NEW)
    record, used = (home / "config" / activation.RECORD).read_text(encoding="utf-8"), _text(home)
    with monkeypatch.context() as patch:
        patch.setattr(activation, "write_text", _failing_on(name))
        patch.setattr(config_edit, "write_text", _failing_on(name))
        with pytest.raises(OSError, match="disk full"):
            activation.activate(home, {"PADOS_DB_NAME": "pados_third"})
    assert _text(home) == used and (home / "config" / activation.RECORD).read_text(encoding="utf-8") == record
    activation.switch_back(home)
    assert parse_env_text(_text(home)) == parse_env_text(OLD)


def test_the_way_back_is_written_before_the_change(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the computer stops in between, the record is there and leads to the configuration in use."""
    def stops(*_args: Any, **_kwargs: Any) -> None:
        kept.append((home / "config" / activation.RECORD).read_text(encoding="utf-8"))

    kept: list[str] = []
    monkeypatch.setattr(activation, "update_config", stops)
    activation.activate(home, NEW)
    assert '"PADOS_DB_NAME": "pados"' in kept[0]


@pytest.mark.parametrize("value", ["a\nPADOS_API_HOST=0.0.0.0", " a", "'a'", "sk-ant-api03-" + "a" * 40])
def test_a_value_that_is_not_one_plain_line_is_refused(home: Path, value: str) -> None:
    with pytest.raises(ConfigFileError, match="CONFIG_VALUE_REFUSED"):
        activation.activate(home, {"PADOS_DB_NAME": value})
    assert _text(home) == OLD


def test_the_checklist_names_what_a_person_has_to_do_again() -> None:
    steps = {item["step"]: item for item in checklist(parse_env_text(OLD))}
    assert {"PAIRING", "SECURITY_KEYS", "REMOTE_CONSOLE", "MODELS", "DEVICES", "DEVICES_HERE", "API_KEYS", "OLD_COMPUTER"} <= steps.keys()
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


def test_the_person_reads_that_a_database_outside_the_backup_is_older(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setattr(backup_cli, "refuse_while_running", lambda _settings: None)
    monkeypatch.setattr(backup_cli, "_restore", lambda *_: {"status": "RESTORED", "databases": {}, "settings": NEW})
    monkeypatch.setattr(activation, "prepare", lambda *_: "MIGRATED" + activation.OTHERS_PENDING)
    said = backup_cli.run_restore(_arguments(home), lambda _: None)["next"]  # type: ignore[arg-type,return-value]
    assert "pados update --migrate" in said and "不在備份" in said and "--switch-back" in said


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


def _early_set(root: Path, stores: tuple[str, ...] = ("artifacts",), **more: Any) -> Path:
    """What `pados backup` of the checkpoint before this release wrote: stores and files, and not where they lay."""
    entries = []
    for store in stores:
        stored = root / "files" / store / "job" / "out.txt"
        stored.parent.mkdir(parents=True)
        stored.write_text("evidence", encoding="utf-8")
        entries.append({"path": stored.relative_to(root).as_posix(), "bytes": 8, "sha256": hashlib.sha256(b"evidence").hexdigest()})
    root.mkdir(exist_ok=True)
    (root / backup.MANIFEST).write_text(json.dumps({
        "schema": backup.SCHEMA, "created_at": "2026-12-23T00:00:00+00:00", "encrypted": False, "stores": list(stores), "databases": [], "files": entries,
        "left_out": {"links": {}, "missing_stores": [], "missing_databases": [], "project_workspaces": []}, **more}), encoding="utf-8")
    (root / backup.SEAL).write_text(hashlib.sha256((root / backup.MANIFEST).read_bytes()).hexdigest(), encoding="ascii")
    return root


def test_a_backup_that_does_not_say_where_its_files_lay_is_not_put_to_use(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its databases go on naming the files in use, so the restored PADOS would work in the original ones."""
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setattr(backup_cli, "refuse_while_running", lambda _settings: None)
    monkeypatch.setattr(activation, "prepare", lambda *_: "CURRENT")
    monkeypatch.setattr(backup_targets, "new_targets", lambda *_, **__: pytest.fail("nothing may be made"))
    source = _early_set(tmp_path / "early")
    with pytest.raises(BackupError, match="BACKUP_WITHOUT_PLACES"):
        backup_cli.run_restore(_arguments(home, source=str(source)), lambda _args: Settings(_env_file=None))
    assert _text(home) == OLD and not (home / "config" / activation.RECORD).exists()
    said = backup_cli.message("BACKUP_WITHOUT_PLACES", backup_cli.RESTORE_FAILED)
    assert "--files-to" in said and "--suffix" in said and "還原" in said


def test_an_early_backup_can_still_be_taken_out(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def targets(*_: Any, files_to: Path, **__: Any) -> Iterator[backup_targets.Targets]:
        files_to.mkdir()
        yield backup_targets.Targets({}, files_to)

    monkeypatch.setattr(backup_targets, "new_targets", targets)
    arguments = _arguments(home, activate=False, source=str(_early_set(tmp_path / "early")), suffix="old", files_to=str(tmp_path / "out"))
    assert backup_cli.run_restore(arguments, lambda _args: Settings(_env_file=None))["status"] == "RESTORED"
    assert (tmp_path / "out" / "artifacts" / "job" / "out.txt").read_text(encoding="utf-8") == "evidence"


def test_only_stored_files_without_a_place_stop_an_activation() -> None:
    files = [{"path": "files/artifacts/a"}, {"path": "files/owner-settings/settings.json"}, {"path": "files/corpus-operator/b"}]
    place = {"artifacts": {"was": "/a", "store": "artifacts", "folder": "."}}
    assert backup_places.stores_without_a_place({"files": files}) == ["artifacts"]
    assert backup_places.stores_without_a_place({"files": files, "places": place}) == []
    assert backup_places.stores_without_a_place({"files": []}) == []
