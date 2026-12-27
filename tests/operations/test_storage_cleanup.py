# SPDX-License-Identifier: AGPL-3.0-only
"""Cleanup: preview, confirmation bound to it, and the classes that can never be in a plan."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from pados.config import Settings
from pados.control.resource_summary import filesystem_metrics, storage_locations
from pados.enterprise.classification import DataClassification
from pados.install import backup_targets
from pados.lifecycle.accounting import LocationStatus, account_storage, storage_report
from pados.operability.log_settings import log_policy
from pados.operations import storage_cleanup
from pados.operations.storage_cleanup import CleanupRefused
from pados.remote.staging import StagingArea

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
OLD = (NOW - timedelta(days=40)).timestamp()


def _file(path: Path, *, old: bool = True, data: bytes = b"x" * 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stamp = OLD if old else NOW.timestamp()
    os.utime(path, (stamp, stamp))
    return path


def _leftover(folder: Path) -> Path:
    """What a restore leaves that was killed while it had its script."""
    script = _file(folder / backup_targets.SCRIPT)
    backup_targets.mark_scratch(folder)
    return script


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Settings, Path]]:
    monkeypatch.delenv("PADOS_HOME", raising=False)
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    runtime = tmp_path / "runtime"
    monkeypatch.setattr(storage_cleanup, "app_root", lambda: tmp_path, raising=False)  # the checkout, whose own folder is `runtime`
    settings = Settings(_env_file=None, PADOS_ARTIFACT_ROOT=str(runtime / "artifacts"),
                        PADOS_PRODUCT_WORKSPACE_ROOT=str(tmp_path / "projects"))
    yield settings, runtime


def test_the_plan_holds_only_expired_files_that_pados_owns(world: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, runtime = world
    logs = runtime / "logs"
    _file(logs / "pados-api.000001.log")
    _file(logs / "pados-api.000002.log")  # the current segment, however old
    _file(logs / "server-1.log")  # written by an earlier version
    _file(logs / "my-notes.txt")
    _file(logs / "api-new.out.log", old=False)
    _file(runtime / "cache" / "a.bin")
    _file(runtime / "artifacts" / "worker_jobs" / "j1" / "receipt.json")
    _file(tmp_path / "projects" / "p" / "README.md")
    _file(runtime / "backups" / "b" / "backup-manifest.json")
    leftover = _leftover(tmp_path / "tmp" / "pados-restore-abc")

    plan = storage_cleanup.preview(settings, now=NOW)

    assert {(row["class"], row["name"]) for row in plan["files"]} == {
        ("runtime_logs", "pados-api.000001.log"), ("runtime_logs", "server-1.log"),
        ("runtime_cache", "a.bin"), ("restore_leftovers", "restore.sql")}
    before = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    result = storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=plan["generated_at"],
                                   now=NOW + timedelta(minutes=1))
    after = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    assert result["deleted"] == 4 and result["bytes_freed"] == 400 and len(before) - len(after) == 5  # and the mark
    assert (logs / "my-notes.txt").exists() and not leftover.parent.exists()


@pytest.mark.parametrize("configured", [False, True])
def test_an_installation_counts_the_logs_that_its_cleanup_removes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configured: bool) -> None:
    """The page said LOCATION_NOT_MEASURED: it looked beside the artifacts, and an installation keeps its logs in its own folder."""
    home = tmp_path / "home"
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(home / "config" / "pados.env"))  # as the commands of an installation set it
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    logs = tmp_path / "elsewhere" if configured else home / "logs"
    settings = Settings(_env_file=None, PADOS_ARTIFACT_ROOT=str(home / "data" / "artifacts"),
                        **({"PADOS_LOG_DIR": str(logs)} if configured else {}))
    assert log_policy(settings).directory == logs.resolve()
    _file(logs / "pados-api.000001.log")
    _file(logs / "pados-api.000002.log")
    found = {row.location_id: row for row in storage_locations(settings)}["runtime_logs"]
    assert found.root == logs.resolve() and found.status is LocationStatus.MEASURED
    shown = {item.metric_id: item for item in filesystem_metrics(account_storage([found], now=NOW).locations, NOW)}
    assert shown["operational_logs"].value == 200
    assert [row["name"] for row in storage_cleanup.preview(settings, now=NOW)["files"]] == ["pados-api.000001.log"]
    report = storage_report(settings, runtime_root=tmp_path / "runtime", log_root=log_policy(settings).directory, now=NOW)
    assert next(row for row in report["locations"] if row["location_id"] == "runtime_logs")["bytes"] == 200


def test_a_folder_that_is_only_called_runtime_is_not_ours(world: tuple[Settings, Path], tmp_path: Path) -> None:
    """The name `runtime` says nothing: another application can have such a folder with a cache of its own."""
    settings, _ = world
    theirs = _file(tmp_path / "research" / "runtime" / "cache" / "theirs.bin")
    settings = settings.model_copy(update={"artifact_root": str(tmp_path / "research" / "runtime" / "artifacts")})
    plan = storage_cleanup.preview(settings, now=NOW)
    storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=plan["generated_at"], now=NOW)
    assert plan["files"] == [] and theirs.exists()


@pytest.mark.parametrize("change", ["new", "edited", "gone"])
def test_a_confirmation_is_for_exactly_the_files_that_were_shown(world: tuple[Settings, Path], change: str) -> None:
    settings, runtime = world
    shown = _file(runtime / "cache" / "a.bin")
    other = _file(runtime / "cache" / "b.bin")
    plan = storage_cleanup.preview(settings, now=NOW)
    if change == "new":
        _file(runtime / "cache" / "c.bin")
    elif change == "edited":
        _file(shown, data=b"changed")
    else:
        shown.unlink()
    with pytest.raises(CleanupRefused, match="STORAGE_PLAN_CHANGED"):
        storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=plan["generated_at"], now=NOW)
    assert other.exists()


def test_an_old_future_or_unreadable_plan_time_deletes_nothing(world: tuple[Settings, Path]) -> None:
    settings, runtime = world
    kept = _file(runtime / "cache" / "a.bin")
    plan = storage_cleanup.preview(settings, now=NOW)
    for at, now in ((plan["generated_at"], NOW + timedelta(minutes=16)), (plan["generated_at"], NOW - timedelta(minutes=1)),
                    ("yesterday", NOW), ("2026-12-23T12:00:00", NOW)):
        with pytest.raises(CleanupRefused):
            storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=at, now=now)
    assert kept.exists()


def test_a_cache_inside_a_project_folder_is_refused(world: tuple[Settings, Path]) -> None:
    settings, runtime = world
    _file(runtime / "cache" / "a.bin")
    overlapping = settings.model_copy(update={"product_workspace_root": str(runtime)})
    with pytest.raises(CleanupRefused, match="PURGE_SCOPE_OVERLAPS_PROTECTED"):
        storage_cleanup.preview(overlapping, now=NOW)


def test_an_invalid_storage_policy_stops_the_cleanup(world: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, _ = world
    broken = tmp_path / "policy.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(CleanupRefused, match="STORAGE_POLICY_INVALID"):
        storage_cleanup.preview(settings.model_copy(update={"storage_policy_path": str(broken)}), now=NOW)


def test_a_folder_of_a_person_with_such_a_name_is_never_in_the_plan(world: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, _ = world
    temporary = tmp_path / "tmp"
    mine = [_file(temporary / "pados-restore-research" / name) for name in ("notes.txt", "restore.sql", "old/export.sql")]
    renamed = _leftover(temporary / "pados-restore-ab12cd34").parent.rename(temporary / "pados-restore-kept")
    beside = _file(_leftover(temporary / "pados-restore-ef56ab78").with_name("notes.txt"))  # added to a real leftover
    plan = storage_cleanup.preview(settings, now=NOW)
    assert [(row["class"], row["name"]) for row in plan["files"]] == [("restore_leftovers", "restore.sql")]
    storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=plan["generated_at"], now=NOW)
    assert all(path.exists() for path in (*mine, renamed / "restore.sql", beside))
    assert not beside.with_name("restore.sql").exists()


def test_a_cache_beside_artifacts_that_the_owner_placed_is_not_ours(world: tuple[Settings, Path], tmp_path: Path) -> None:
    settings, runtime = world
    _file(runtime / "cache" / "a.bin")
    mine = _file(tmp_path / "study" / "cache" / "only-copy.bin")
    elsewhere = settings.model_copy(update={"artifact_root": str(tmp_path / "study" / "artifacts")})
    assert storage_cleanup.runtime_root(elsewhere) == mine.parents[1]
    assert storage_cleanup.preview(elsewhere, now=NOW)["files"] == []
    assert [row["name"] for row in storage_cleanup.preview(settings, now=NOW)["files"]] == ["a.bin"]


def test_a_restore_marks_its_folder_before_it_writes(world: tuple[Settings, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real step, killed while pg_restore writes the script: what is left is recognized."""
    settings, _ = world

    class Killed(BaseException):
        pass

    def feed(*_: object) -> None:
        [folder] = (tmp_path / "tmp").iterdir()
        shutil.copytree(folder, tmp_path / "seen" / folder.name)
        raise Killed

    monkeypatch.setattr(backup_targets, "server_version", lambda *_: 160000)
    with pytest.raises(Killed):
        backup_targets.load(SimpleNamespace(feed=feed), settings, "pados", [])  # type: ignore[arg-type]
    assert list((tmp_path / "tmp").iterdir()) == []
    [left] = (tmp_path / "seen").iterdir()
    assert backup_targets.is_own_scratch(left) and (left / backup_targets.SCRIPT).is_file()


def test_an_empty_restore_folder_that_was_not_planned_stays(world: tuple[Settings, Path], tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """A restore that runs now has made its folder and not yet written its script."""
    settings, _ = world
    temporary, original = tmp_path / "tmp", storage_cleanup.apply_purge
    planned = _leftover(temporary / "pados-restore-dead").parent
    (temporary / "pados-restore-running").mkdir()
    empty = temporary / "pados-restore-old"
    empty.mkdir()
    os.utime(empty, (OLD, OLD))

    def purge(*arguments: object, **options: object) -> object:
        (temporary / "pados-restore-later").mkdir()
        return original(*arguments, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(storage_cleanup, "apply_purge", purge)
    now = datetime.now(UTC)
    plan = storage_cleanup.preview(settings, now=now)
    storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=plan["generated_at"], now=now)
    assert not planned.exists() and not empty.exists()
    assert sorted(path.name for path in temporary.iterdir()) == ["pados-restore-later", "pados-restore-running"]


def test_expired_uploads_go_as_whole_records_and_only_after_their_window(world: tuple[Settings, Path],
                                                                         tmp_path: Path) -> None:
    settings, _ = world
    area = StagingArea(tmp_path / "remote" / "staging", project_ceiling=lambda _: DataClassification.INTERNAL)

    def upload(name: str, days: float) -> Path:
        staged = area.stage(project_id="p", actor_id="owner", name=name, content=b"same", classification="INTERNAL")
        folder = area.root / staged.staged_id
        stamp = (NOW - timedelta(days=days)).timestamp()
        for path in folder.iterdir():
            os.utime(path, (stamp, stamp))
        return folder

    expired, second = upload("a.txt", 3), upload("a.txt", 3)  # one stored copy under two names
    quarantined, fresh = upload("tool.exe", 3), upload("b.txt", 0.5)
    ledger = _file(tmp_path / "remote" / "ledger.jsonl")
    remote = tmp_path / "remote.json"
    remote.write_text(json.dumps({"bind_host": "127.0.0.1", "staging_root": str(area.root), "ledger_path": str(ledger),
                                  "actors": []}), encoding="utf-8")
    settings = settings.model_copy(update={"remote_config": str(remote)})

    plan = storage_cleanup.preview(settings, now=NOW)

    assert {row["name"] for row in plan["files"] if row["class"] == "remote_staging"} == {expired.name, second.name}
    result = storage_cleanup.apply(settings, plan_hash=plan["plan_hash"], generated_at=plan["generated_at"], now=NOW)
    assert result["not_deleted"] == []
    assert not expired.exists() and not second.exists()
    assert quarantined.exists() and fresh.exists() and ledger.exists()


def test_an_interrupted_removal_of_an_upload_is_finished_by_the_next_cleanup(
        world: tuple[Settings, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The process ends after the first file of the record went; nothing may be left that no later plan can see."""
    from pados.lifecycle.fswalk import FileIdentity, PinnedDir, WalkStats, open_root
    from pados.lifecycle.purge import PurgeScope, apply_purge, plan_purge
    from pados.lifecycle.accounting import PurgeUnit
    from pados.lifecycle.retention import DataKind

    area = StagingArea(tmp_path / "staging", project_ceiling=lambda _: DataClassification.INTERNAL)
    staged = area.stage(project_id="p", actor_id="owner", name="a.txt", content=b"x", classification="INTERNAL")
    folder = area.root / staged.staged_id
    stamp = (NOW - timedelta(days=3)).timestamp()
    for path in folder.iterdir():
        os.utime(path, (stamp, stamp))
    scope = PurgeScope("remote_staging", area.root, DataKind.TEMPORARY_UPLOAD, PurgeUnit.STAGED_RECORD)
    with open_root(area.root) as opened:
        platform_dir = type(opened)
    scan, unlink, removed = platform_dir.scan, platform_dir.unlink_verified, []

    def record_first(self: PinnedDir, budget: WalkStats) -> list[tuple[str, os.stat_result]]:
        return sorted(scan(self, budget), key=lambda entry: entry[0], reverse=True)  # a directory has no fixed order

    def interrupted(self: PinnedDir, name: str, identity: FileIdentity) -> bool:
        if removed:
            raise KeyboardInterrupt
        removed.append(name)
        return unlink(self, name, identity)

    with monkeypatch.context() as patch:
        patch.setattr(platform_dir, "scan", record_first)
        patch.setattr(platform_dir, "unlink_verified", interrupted)
        plan = plan_purge([scope], now=NOW)
        assert plan.items
        with pytest.raises(KeyboardInterrupt):
            apply_purge(plan, approved_plan_hash=plan.plan_hash, now=NOW)
    assert [path.name for path in folder.iterdir()] == ["record.json"]
    again = plan_purge([scope], now=NOW)
    apply_purge(again, approved_plan_hash=again.plan_hash, now=NOW)
    assert not folder.exists()
