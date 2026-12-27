# SPDX-License-Identifier: AGPL-3.0-only
"""Injected failures: each one gets its own code and a next step, and nothing is changed by looking."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from pados.config import Settings
from pados.install import backup_targets, doctor_recovery, local_postgres, update_safety
from pados.install.backup_errors import BackupError


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("PADOS_HOME", raising=False)
    (tmp_path / "tmp").mkdir()
    (tmp_path / "home" / "runtime").mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    return tmp_path / "home"


def link_folder(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _settings(home: Path, **values: str) -> Settings:
    return Settings(_env_file=None, **{
        "PADOS_ARTIFACT_ROOT": str(home / "data" / "artifacts"), "PADOS_IDENTITY_STORE_DIR": str(home / "state" / "identity"),
        "PADOS_LOG_DIR": str(home / "logs"), "PADOS_BACKUP_ROOT": str(home / "backups"),
        "PADOS_IDENTITY_SESSIONS_ENABLED": "true", "PADOS_ENTERPRISE_CONFIG": "", "PADOS_COMPUTE_NODES_CONFIG": "",
        "PADOS_CONNECTIVITY_CONFIG": "", "PADOS_MACHINES_CONFIG": "", "PADOS_REMOTE_CONFIG": "",
        "PADOS_STORAGE_POLICY": "", **values})


def test_a_full_disk_is_named_with_the_places_on_it(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: SimpleNamespace(total=10**12, used=10**12, free=1024))
    item = doctor_recovery.check_disk_space(home, _settings(home))
    assert (item["status"], item["code"]) == ("BLOCKED", "DISK_FULL") and "pados storage cleanup" in item["action"]
    assert "logs" in item["summary"] and "backups" in item["summary"]


def test_an_update_that_stopped_halfway(home: Path) -> None:
    assert doctor_recovery.check_interrupted_update(home, None)["code"] == "NO_INTERRUPTED_UPDATE"
    (home / "runtime" / "1.2.3.partial-77").mkdir()
    assert doctor_recovery.check_interrupted_update(home, None)["code"] == "UPDATE_INTERRUPTED"
    lanes = {"lanes": [{"lane": "operational", "state": "CURRENT"}, {"lane": "corpus", "state": "UPGRADE_AVAILABLE"}]}
    item = doctor_recovery.check_interrupted_update(home, lanes)
    assert (item["status"], item["code"]) == ("BLOCKED", "MIGRATION_INTERRUPTED") and "--migrate" in item["action"]


def test_earlier_copies_of_the_program_are_named_and_are_no_problem(home: Path) -> None:
    (home / "runtime" / "1.2.3.replaced-1798211562763-77").mkdir()
    item = doctor_recovery.check_interrupted_update(home, None)
    assert (item["status"], item["code"]) == ("PASS", "NO_INTERRUPTED_UPDATE")
    assert "delete" in item["summary"] and item["details"]["earlier_copies"] == ["1.2.3.replaced-1798211562763-77"]


def test_a_killed_restore_leaves_named_databases_and_readable_data(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor_recovery, "_unfinished_databases", lambda _settings: ["pados_new"])
    script = Path(tempfile.gettempdir()) / "pados-restore-x1" / "restore.sql"
    script.parent.mkdir()
    script.write_text("-- data", encoding="utf-8")
    backup_targets.mark_scratch(script.parent)
    item = doctor_recovery.check_interrupted_restore(_settings(home), reachable=True)
    assert item["code"] == "RESTORE_INTERRUPTED" and item["details"]["databases"] == ["pados_new"]
    assert item["details"]["temporary"][0]["path"] == str(script.parent) and script.exists()


def test_only_what_a_restore_marked_is_named_for_deletion(home: Path) -> None:
    temporary = Path(tempfile.gettempdir())
    for name in ("pados-restore-ours", "pados-restore-research", "pados-restore-early", "pados-restore-empty"):
        (temporary / name).mkdir()
    backup_targets.mark_scratch(temporary / "pados-restore-ours")
    (temporary / "pados-restore-research" / "paper.txt").write_text("mine", encoding="utf-8")
    (temporary / "pados-restore-early" / "restore.sql").write_text("-- data", encoding="utf-8")
    (temporary / "pados-restore-notes.txt").write_text("mine", encoding="utf-8")
    item = doctor_recovery.check_interrupted_restore(_settings(home), reachable=True)
    assert item["code"] == "RESTORE_INTERRUPTED" and "delete the listed" in item["action"]
    assert [row["path"] for row in item["details"]["temporary"]] == [str(temporary / "pados-restore-ours")]
    named = doctor_recovery.check_unproven_restores()[0]
    assert (named["status"], named["code"]) == ("WARNING", "RESTORE_LEFTOVERS_NAMED")
    assert named["details"]["folders"] == [str(temporary / f"pados-restore-{name}") for name in ("early", "research")]
    assert "look into" in named["action"] and "delete the listed" not in named["action"]
    shutil.rmtree(temporary / "pados-restore-early")
    assert doctor_recovery.check_unproven_restores()[0]["status"] == "PASS"  # nothing in it looks like a script of a restore
    shutil.rmtree(temporary / "pados-restore-research")
    assert doctor_recovery.check_unproven_restores() == []


@pytest.mark.parametrize("marked", [True, False])
def test_the_doctor_does_not_look_through_a_link(home: Path, tmp_path: Path, marked: bool) -> None:
    link, outside = Path(tempfile.gettempdir()) / "pados-restore-research", tmp_path / "pados-restore-research"
    outside.mkdir()
    (outside / "restore.sql").write_text("mine", encoding="utf-8")
    if marked:
        backup_targets.mark_scratch(outside)
    link_folder(link, outside)
    assert doctor_recovery.check_unproven_restores() == []
    assert "temporary" not in (doctor_recovery.check_interrupted_restore(_settings(home), reachable=False).get("details") or {})


def test_the_mark_of_an_undo_is_not_read_through_a_link(home: Path, tmp_path: Path) -> None:
    name, number = "undo-20261227010101", "a" * 32
    outside = tmp_path / name
    outside.mkdir()
    (outside / update_safety.SCRATCH_MARK).write_text(
        json.dumps({"schema": update_safety.SCRATCH_SCHEMA, "folder": name, "undo": number}), encoding="utf-8")
    assert update_safety._number_of(outside) == number
    (home / "cache").mkdir()
    link_folder(home / "cache" / name, outside)
    assert update_safety._own_folders(home, {number}) == set()


def test_a_folder_of_a_database_setup_without_its_mark_is_named(home: Path) -> None:
    assert doctor_recovery.check_unproven_clusters(home) == []
    folder = home / "data" / "postgres" / "new-deadbeef"
    folder.mkdir(parents=True)
    assert doctor_recovery.check_unproven_clusters(home)[0]["details"]["folders"] == [str(folder)]
    local_postgres.mark_staging(folder)
    assert doctor_recovery.check_unproven_clusters(home) == []


def test_copies_of_an_undo_that_nobody_can_prove_are_named_only(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mine = home / "cache" / "undo-notes"
    mine.mkdir(parents=True)
    settings = _settings(home)
    monkeypatch.setattr(update_safety, "_names", lambda _settings: {"other", f"{settings.operational_database_name}_undo20261227010000"})
    item = doctor_recovery.check_undo_copies(home, settings, reachable=True)
    assert (item["status"], item["code"]) == ("PASS", "UNDO_COPIES_NAMED") and item["details"]["folders"] == [str(mine)]
    assert item["details"]["databases"] == [f"{settings.operational_database_name}_undo20261227010000"] and mine.is_dir()

    def down(_settings: Settings) -> set[str]:
        raise BackupError("DATABASE_NOT_READABLE")

    monkeypatch.setattr(update_safety, "_names", down)
    for reachable in (False, True):  # the folders are there whether the database answers or not
        item = doctor_recovery.check_undo_copies(home, settings, reachable=reachable)
        assert item["code"] == "UNDO_COPIES_NAMED" and item["details"]["folders"] == [str(mine)]
        assert item["details"]["databases"] is None and "could not be asked" in item["summary"]
    mine.rmdir()
    for reachable in (False, True):
        item = doctor_recovery.check_undo_copies(home, settings, reachable=reachable)
        assert (item["status"], item["code"]) == ("WARNING", "NOT_ASSESSED")


def test_a_killed_backup_and_a_database_that_is_down(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(_settings: Settings) -> list[str]:
        raise BackupError("DATABASE_NOT_READABLE")

    monkeypatch.setattr(doctor_recovery, "_unfinished_databases", down)
    settings = _settings(home)
    assert doctor_recovery.check_interrupted_restore(settings, reachable=False)["code"] == "NOT_ASSESSED"
    (home / "backups").mkdir()
    (home / "backups" / ".monday.ab12.partial").write_bytes(b"half")
    item = doctor_recovery.check_interrupted_restore(settings, reachable=True)
    assert item["code"] == "BACKUP_INTERRUPTED" and item["details"]["files"] == [str(home / "backups" / ".monday.ab12.partial")]
    (home / "backups" / ".monday.ab12.partial").unlink()
    cold = home / "cold"
    (cold / ".old.partial").mkdir(parents=True)
    moved = settings.model_copy(update={"cold_storage_root": str(cold)})
    item = doctor_recovery.check_interrupted_restore(moved, reachable=True)
    assert item["details"]["files"] == [str(cold / ".old.partial")]


def test_a_damaged_optional_file_a_damaged_policy_and_a_damaged_identity_store(home: Path) -> None:
    broken = home / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    settings = _settings(home, PADOS_REMOTE_CONFIG=str(broken), PADOS_STORAGE_POLICY=str(broken))
    item = doctor_recovery.check_configured_files(settings)
    assert item["code"] == "CONFIGURED_FILE_DAMAGED"
    assert set(item["details"]["files"]) == {"remote_configuration", "storage_policy"}
    from pados.identity.sessions import IdentityService

    service = IdentityService(settings)
    service.store.server_key()
    service.store.path.write_text("{ cut off", encoding="utf-8")
    item = doctor_recovery.check_configured_files(settings)
    assert (item["status"], item["code"]) == ("BLOCKED", "IDENTITY_STORE_DAMAGED")
    assert service.store.path.read_text(encoding="utf-8") == "{ cut off"


def test_refused_and_waiting_identity_events(home: Path) -> None:
    from pados.identity.audit import SPOOL_BYTES

    settings = _settings(home)
    assert doctor_recovery.check_identity_audit(settings)["code"] == "IDENTITY_AUDIT_OK"
    spool = home / "state" / "identity" / "audit"
    spool.mkdir(parents=True)
    (spool / f"batch-{1:020d}-0a1b2c3d.jsonl").write_bytes(b"x" * (SPOOL_BYTES // 2 + 1))
    assert doctor_recovery.check_identity_audit(settings)["code"] == "IDENTITY_AUDIT_WAITS"
    (spool / f"batch-{2:020d}-0a1b2c3d.rejected").write_text("{}", encoding="utf-8")
    assert doctor_recovery.check_identity_audit(settings)["code"] == "IDENTITY_AUDIT_BATCH_REJECTED"
