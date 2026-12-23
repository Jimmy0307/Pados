# SPDX-License-Identifier: AGPL-3.0-only
"""The backup folder: listing, checking, and the move to cold storage that deletes only after a verified copy."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from pados.config import Settings
from pados.install import backup, backup_crypto
from pados.install.backup_errors import BackupError
from pados.operations import backup_sets

CHEAP = backup_crypto.KdfCost(memory_kib=19 * 1024, iterations=1, lanes=1)


def _plain(root: Path, name: str) -> Path:
    path = root / name
    stored = path / "files" / "artifacts" / "a.txt"
    stored.parent.mkdir(parents=True)
    stored.write_text("evidence", encoding="utf-8")
    entry = {"path": "files/artifacts/a.txt", "size": 8, "sha256": hashlib.sha256(b"evidence").hexdigest()}
    manifest = {"schema": backup.SCHEMA, "databases": [], "files": [entry], "left_out": {}}
    (path / backup.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    (path / backup.SEAL).write_text(hashlib.sha256((path / backup.MANIFEST).read_bytes()).hexdigest(), encoding="ascii")
    return path


def _encrypted(root: Path, name: str) -> Path:
    path = root / name
    with path.open("wb") as handle:
        opened = backup_crypto.begin(handle, backup_crypto.passphrase("a long enough phrase"), cost=CHEAP)
        writer = backup_crypto.ChunkWriter(handle, opened)
        writer.write(b"data")
        writer.finish()
    return path


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    (tmp_path / "backups").mkdir()
    (tmp_path / "cold").mkdir()
    return Settings(_env_file=None, PADOS_BACKUP_ROOT=str(tmp_path / "backups"),
                    PADOS_COLD_STORAGE_ROOT=str(tmp_path / "cold"))


def test_only_backups_are_listed_and_unfinished_ones_are_named(settings: Settings, tmp_path: Path) -> None:
    root = tmp_path / "backups"
    _plain(root, "monday")
    _encrypted(root, "tuesday.padosbackup")
    (root / "notes.txt").write_text("mine", encoding="utf-8")
    (root / ".wednesday.ab12.partial").write_bytes(b"half")
    listing = backup_sets.list_sets(backup_sets.backup_root(settings))
    assert {(row["name"], row["kind"]) for row in listing["sets"]} == {
        ("monday", "PLAIN"), ("tuesday.padosbackup", "ENCRYPTED")}
    assert listing["unfinished"] == [".wednesday.ab12.partial"]


def test_a_check_says_what_it_could_not_check(settings: Settings, tmp_path: Path) -> None:
    root = tmp_path / "backups"
    plain, sealed = _plain(root, "monday"), _encrypted(root, "tuesday")
    assert backup_sets.verify_set(root, "monday")["result"] == "VERIFIED"
    assert backup_sets.verify_set(root, "tuesday") == {
        "name": "tuesday", "kind": "ENCRYPTED", "result": "HEADER_READABLE", "content_checked": False}
    (plain / "files" / "artifacts" / "a.txt").write_text("changed", encoding="utf-8")
    sealed.write_bytes(sealed.read_bytes()[:300])
    for name, code in (("monday", "BACKUP_CONTENT_MISMATCH"), ("tuesday", "BACKUP_DAMAGED_OR_INCOMPLETE")):
        with pytest.raises(BackupError, match=code):
            backup_sets.verify_set(root, name)


@pytest.mark.parametrize("name", ["..", "../backups/monday", ".hidden", "", "a/b", "a\\b", "C:x", "missing"])
def test_a_name_cannot_leave_the_backup_folder(tmp_path: Path, settings: Settings, name: str) -> None:
    with pytest.raises(BackupError, match="BACKUP_NOT_FOUND"):
        backup_sets.verify_set(tmp_path / "backups", name)


def test_a_move_is_previewed_verified_and_then_deletes_the_original(settings: Settings, tmp_path: Path) -> None:
    source = _plain(tmp_path / "backups", "monday")
    plan = backup_sets.plan_move(settings, "monday")
    assert source.exists() and not (tmp_path / "cold" / "monday").exists()
    with pytest.raises(BackupError, match="STORAGE_PLAN_CHANGED"):
        backup_sets.apply_move(settings, "monday", plan_hash="0" * 64)
    assert backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])["status"] == "MOVED"
    assert not source.exists()
    assert backup.verify(tmp_path / "cold" / "monday")["files"][0]["path"] == "files/artifacts/a.txt"
    assert [path.name for path in (tmp_path / "cold").iterdir()] == ["monday"]


@pytest.mark.parametrize("fault", ["corrupted", "disk_full"])
def test_a_bad_copy_keeps_the_original(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       fault: str) -> None:
    source = _encrypted(tmp_path / "backups", "tuesday")
    plan = backup_sets.plan_move(settings, "tuesday")

    def copy(_from: Path, to: Path) -> None:
        if fault == "disk_full":
            raise OSError(28, "No space left on device")
        to.write_bytes(b"other bytes")

    monkeypatch.setattr(shutil, "copyfile", copy)
    with pytest.raises(BackupError, match="COLD_STORAGE_COPY_MISMATCH" if fault == "corrupted" else "DISK_FULL"):
        backup_sets.apply_move(settings, "tuesday", plan_hash=plan["plan_hash"])
    assert source.exists() and list((tmp_path / "cold").iterdir()) == []


def test_cold_storage_must_be_configured_reachable_and_elsewhere(settings: Settings, tmp_path: Path) -> None:
    _plain(tmp_path / "backups", "monday")
    for value, code in (("", "COLD_STORAGE_NOT_CONFIGURED"), (str(tmp_path / "gone"), "COLD_STORAGE_UNREACHABLE"),
                        (str(tmp_path / "backups" / "cold"), "COLD_STORAGE_OVERLAPS_BACKUPS")):
        with pytest.raises(BackupError, match=code):
            backup_sets.plan_move(settings.model_copy(update={"cold_storage_root": value}), "monday")
