# SPDX-License-Identifier: AGPL-3.0-only
"""The backup folder: listing, checking, and the move to cold storage that deletes only after a verified copy."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from pados.config import Settings
from pados.identity import private_folders
from pados.install import backup, backup_crypto, backup_encrypted
from pados.install.backup_errors import KEY_MESSAGES, BackupError
from pados.lifecycle import durable, held_tree
from pados.operations import backup_sets
from pados.lifecycle.fswalk import FileIdentity
from tests.windows_links import create_link_or_skip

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


def test_a_linked_folder_is_not_a_backup(settings: Settings, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    outside = _plain(tmp_path / "elsewhere", "private")
    create_link_or_skip(outside, tmp_path / "backups" / "monday", directory=True)
    assert backup_sets.list_sets(tmp_path / "backups")["sets"] == []
    with pytest.raises(BackupError, match="BACKUP_NOT_FOUND"):
        backup_sets.plan_move(settings, "monday")


@pytest.mark.parametrize("record", [{"backup": "HERE"}, {"backup": None, "pending": {"backup": "HERE"}}])
def test_the_backup_of_the_way_back_is_not_moved(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 record: dict[str, object]) -> None:
    """`pados update --rollback --with-backup` and the recovery of an update look for it where current.json says."""
    source, home = _plain(tmp_path / "backups", "monday"), tmp_path / "home"
    _plain(tmp_path / "backups", "older")
    (home / "runtime").mkdir(parents=True)
    text = json.dumps({"schema": "pados.cli.runtime-current.v1", "version": "1", **record}).replace('"HERE"', json.dumps(str(source)))
    (home / "runtime" / "current.json").write_text(text, encoding="utf-8")
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(home / "config" / "pados.env"))
    with pytest.raises(BackupError, match="BACKUP_OF_THE_WAY_BACK"):
        backup_sets.plan_move(settings, "monday")
    assert backup_sets.plan_move(settings, "older")["name"] == "older"
    assert "copy" in KEY_MESSAGES["BACKUP_OF_THE_WAY_BACK"]
    (home / "runtime" / "current.json").write_text("{", encoding="utf-8")
    assert backup_sets.plan_move(settings, "monday")["name"] == "monday"


@pytest.mark.parametrize("error", [PermissionError(13, "access denied"), OSError(22, "The security ID structure is invalid", None, 1337)])
@pytest.mark.parametrize("kind", ["PLAIN", "ENCRYPTED"])
def test_a_place_that_cannot_keep_our_rights_gets_the_backup_and_says_so(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                         kind: str, error: OSError) -> None:
    """A network share that does not know this account. It is as open as a USB stick with FAT, where the move goes on, too."""
    source = (_plain if kind == "PLAIN" else _encrypted)(tmp_path / "backups", "monday")

    def refused(_path: Path) -> None:
        raise error

    monkeypatch.setattr(private_folders, "_create", refused)
    previous = os.umask(0o022)
    try:
        plan = backup_sets.plan_move(settings, "monday")
        assert plan["others_may_read"] is (kind == "PLAIN") and list((tmp_path / "cold").iterdir()) == []
        result = backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
    finally:
        os.umask(previous)
    assert result["status"] == "MOVED" and not source.exists()
    assert result.get("others_may_read", False) is (kind == "PLAIN")


def test_nothing_readable_is_written_when_the_place_is_more_open_than_the_preview_said(settings: Settings, tmp_path: Path,
                                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    source = _plain(tmp_path / "backups", "monday")
    plan, create, made = backup_sets.plan_move(settings, "monday"), private_folders._create, list[Path]()
    assert plan["others_may_read"] is False
    monkeypatch.setattr(shutil, "copyfile", lambda *_: pytest.fail("no byte may be written"))

    def refused_after(count: int) -> None:
        made.clear()

        def refused(path: Path) -> None:
            made.append(path)
            if len(made) > count:
                raise PermissionError(13, "access denied")
            create(path)

        monkeypatch.setattr(private_folders, "_create", refused)

    previous = os.umask(0o022)
    try:
        for count in (0, 1):  # already at the second look, or only at the folder of the copy
            refused_after(count)
            with pytest.raises(BackupError, match="STORAGE_PLAN_CHANGED"):
                backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
            assert source.exists() and list((tmp_path / "cold").iterdir()) == []
    finally:
        os.umask(previous)


def test_a_place_that_takes_no_folder_is_named_at_the_preview(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _plain(tmp_path / "backups", "monday")

    def refused(*_: object, **__: object) -> None:
        raise PermissionError(13, "access denied")

    monkeypatch.setattr(backup_sets, "make_folder_as_private_as_possible", refused)
    with pytest.raises(BackupError, match="COLD_STORAGE_NOT_WRITTEN"):
        backup_sets.plan_move(settings, "monday")


def test_a_private_copy_says_nothing_about_others(settings: Settings, tmp_path: Path) -> None:
    _plain(tmp_path / "backups", "monday")
    assert "others_may_read" not in backup_sets.apply_move(settings, "monday", plan_hash=backup_sets.plan_move(settings, "monday")["plan_hash"])


def test_a_place_that_cannot_confirm_the_names_is_named_as_such(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows cannot flush a folder on a network share. The files are fine there, but nobody can promise that they stay."""
    source = _plain(tmp_path / "backups", "monday")
    plan = backup_sets.plan_move(settings, "monday")

    def flush(_path: Path) -> None:
        raise OSError(22, "Incorrect function", None, 1)

    monkeypatch.setattr(durable, "_flush", flush)
    with pytest.raises(BackupError, match="COLD_STORAGE_CANNOT_CONFIRM"):
        backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
    assert source.exists() and list((tmp_path / "cold").iterdir()) == [] and "network" in KEY_MESSAGES["COLD_STORAGE_CANNOT_CONFIRM"]


def _added(source: Path) -> Path:
    path = source / "files" / "artifacts" / "new.txt"
    path.write_text("written during the move", encoding="utf-8")
    return path


def _changed(source: Path) -> Path:
    path = source / "files" / "artifacts" / "a.txt"
    path.write_text("EVIDENCE", encoding="utf-8")  # the same size
    return path


@pytest.mark.parametrize("change", [_added, _changed])
def test_a_backup_that_changes_during_the_move_is_kept(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       change: Callable[[Path], Path]) -> None:
    source, original = _plain(tmp_path / "backups", "monday"), Path.rename
    plan, touched = backup_sets.plan_move(settings, "monday"), list[Path]()

    def rename(path: Path, target: Path) -> Path:
        touched.append(change(source))
        return original(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    result = backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
    assert (result["status"], result["reason"]) == ("COPIED_ORIGINAL_KEPT", "ORIGINAL_CHANGED")
    assert touched[0].exists() and (source / backup.MANIFEST).exists()
    assert backup.verify(tmp_path / "cold" / "monday")["files"]  # the copy is what the preview showed


def test_only_planned_files_are_deleted(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file that appears after the last check is still not deleted."""
    source, original = _plain(tmp_path / "backups", "monday"), held_tree.unlink_known
    plan, late = backup_sets.plan_move(settings, "monday"), list[Path]()

    def unlink(root: Path, known: dict[str, FileIdentity]) -> bool:
        late.append(_added(source))
        return original(root, known)

    monkeypatch.setattr(held_tree, "unlink_known", unlink)
    result = backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
    assert (result["status"], result["reason"]) == ("COPIED_ORIGINAL_KEPT", "ORIGINAL_NOT_DELETED")
    assert late[0].read_text(encoding="utf-8") == "written during the move"


@pytest.mark.parametrize("linked", [True, False])
def test_a_folder_that_is_exchanged_after_the_last_check_loses_nothing(settings: Settings, tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch, linked: bool) -> None:
    source, outside = _plain(tmp_path / "backups", "monday"), tmp_path / "outside"
    shutil.copytree(source / "files", outside)
    plan, check = backup_sets.plan_move(settings, "monday"), backup_sets._has_links

    def exchange(path: Path) -> bool:
        found = check(path)
        (source / "files").rename(tmp_path / "moved")
        if linked:
            create_link_or_skip(outside, source / "files", directory=True)
        else:
            outside.rename(source / "files")
        return found

    monkeypatch.setattr(backup_sets, "_has_links", exchange)
    result = backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
    assert (result["status"], result["reason"]) == ("COPIED_ORIGINAL_KEPT", "ORIGINAL_NOT_DELETED")
    assert ((outside if linked else source / "files") / "artifacts" / "a.txt").read_text(encoding="utf-8") == "evidence"
    assert backup.verify(tmp_path / "cold" / "monday")["files"]


def _case_sensitive(folder: Path) -> None:
    if os.name == "nt" and subprocess.run(["fsutil.exe", "file", "setCaseSensitiveInfo", str(folder), "enable"], capture_output=True,
                                          check=False).returncode:
        pytest.skip("this Windows cannot make a case-sensitive folder")


@pytest.mark.parametrize("names", [("Report.txt", "report.txt"), ("Notes/a.txt", "notes/b.txt")])
def test_names_that_the_cold_disk_cannot_tell_apart_keep_the_original(settings: Settings, tmp_path: Path, names: tuple[str, str]) -> None:
    """A backup of Linux on a USB disk: the second file would replace the first, and each one passed its own check."""
    cold = Path(os.environ.get("PADOS_TEST_CASE_INSENSITIVE_FOLDER", str(tmp_path / "cold")))
    if not (cold / "x").parent.joinpath("..", cold.name.upper()).exists():
        pytest.skip("this file system tells names apart by case; name another folder with PADOS_TEST_CASE_INSENSITIVE_FOLDER")
    source = tmp_path / "backups" / "monday"
    source.mkdir()
    _case_sensitive(source)
    entries = []
    for name in names:
        (source / name).parent.mkdir(exist_ok=True)
        (source / name).write_text(name, encoding="utf-8")
        entries.append({"path": name, "size": len(name), "sha256": hashlib.sha256(name.encode()).hexdigest()})
    (source / backup.MANIFEST).write_text(json.dumps({"schema": backup.SCHEMA, "databases": [], "files": entries, "left_out": {}}), encoding="utf-8")
    (source / backup.SEAL).write_text(hashlib.sha256((source / backup.MANIFEST).read_bytes()).hexdigest(), encoding="ascii")
    settings = settings.model_copy(update={"cold_storage_root": str(cold)})
    plan = backup_sets.plan_move(settings, "monday")
    with pytest.raises(BackupError, match="COLD_STORAGE_NAMES_COLLIDE"):
        backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])
    assert [(source / name).read_text(encoding="utf-8") for name in names] == list(names) and list(cold.iterdir()) == []


@pytest.mark.parametrize("kind", ["PLAIN", "ENCRYPTED"])
def test_other_accounts_cannot_read_what_lies_in_cold_storage(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                              kind: str) -> None:
    cold, seen, copy = tmp_path / "cold", list[bool](), shutil.copyfile
    (_plain if kind == "PLAIN" else _encrypted)(tmp_path / "backups", "monday")
    if os.name == "nt":
        subprocess.run(["icacls.exe", str(cold), "/grant", "*S-1-5-32-545:(OI)(CI)R"], capture_output=True, check=True)
    else:
        cold.chmod(0o755)
        previous = os.umask(0o022)

    def private(path: Path) -> bool:
        if os.name == "nt":
            return ";;;BU)" not in private_folders.access_list(path)
        inside = [path, *(item for item in path.parents if item.is_relative_to(cold) and item != cold)]
        return any(not item.stat().st_mode & 0o077 for item in inside)

    def copyfile(origin: Path, target: Path) -> None:
        copy(origin, target)
        seen.append(private(target))

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    try:
        backup_sets.apply_move(settings, "monday", plan_hash=backup_sets.plan_move(settings, "monday")["plan_hash"])
    finally:
        if os.name != "nt":
            os.umask(previous)
    assert seen and all(seen)
    assert all(private(path) for path in cold.rglob("*") if path.is_file())


def test_the_copy_is_durable_before_the_original_goes(settings: Settings, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    source, cold = _plain(tmp_path / "backups", "monday"), tmp_path / "cold"
    plan, seen = backup_sets.plan_move(settings, "monday"), list[tuple[str, bool, bool]]()
    monkeypatch.setattr(durable, "_flush",
                        lambda path: seen.append((path.name, (cold / "monday").exists(), source.exists())))
    assert backup_sets.apply_move(settings, "monday", plan_hash=plan["plan_hash"])["status"] == "MOVED"
    assert {("artifacts", False, True), ("files", False, True), ("monday", False, True)} <= set(seen)
    assert seen[-2:] == [("cold", True, True), ("backups", True, False)]


def test_a_copy_whose_name_may_be_lost_does_not_replace_the_original(settings: Settings, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    source = _encrypted(tmp_path / "backups", "tuesday")
    plan = backup_sets.plan_move(settings, "tuesday")

    def flush(path: Path) -> None:
        if path == tmp_path / "cold":
            raise OSError(22, "not supported")

    monkeypatch.setattr(durable, "_flush", flush)
    result = backup_sets.apply_move(settings, "tuesday", plan_hash=plan["plan_hash"])
    assert (result["status"], result["reason"]) == ("COPIED_ORIGINAL_KEPT", "COLD_STORAGE_NOT_DURABLE")
    assert source.exists() and (tmp_path / "cold" / "tuesday").exists()


def test_a_move_and_a_change_of_the_passphrase_exclude_each_other(settings: Settings, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    source = _encrypted(tmp_path / "backups", "tuesday")
    plan = backup_sets.plan_move(settings, "tuesday")
    monkeypatch.setattr(backup_encrypted, "LOCK_SECONDS", 0.05)
    with backup_encrypted.exclusive(source), pytest.raises(BackupError, match="^BACKUP_BUSY$"):
        backup_sets.apply_move(settings, "tuesday", plan_hash=plan["plan_hash"])
    assert source.exists() and list((tmp_path / "cold").iterdir()) == []
    assert [row["name"] for row in backup_sets.list_sets(tmp_path / "backups")["sets"]] == ["tuesday"]


@pytest.mark.skipif(os.name != "nt", reason="POSIX deletes through the descriptor of the folder")
def test_a_folder_cannot_be_exchanged_while_files_in_it_are_deleted(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    with held_tree._held(tmp_path, ("a", "b")):
        for folder in (tmp_path / "a" / "b", tmp_path / "a"):
            with pytest.raises(PermissionError):
                folder.rename(tmp_path / "moved")
    (tmp_path / "a").rename(tmp_path / "moved")


@pytest.mark.skipif(os.name != "nt", reason="the POSIX half is fsync of a directory")
def test_a_directory_can_be_flushed_on_windows(tmp_path: Path) -> None:
    durable.flush_tree(tmp_path)
    with pytest.raises(FileNotFoundError):
        durable.flush_directory(tmp_path / "gone")
