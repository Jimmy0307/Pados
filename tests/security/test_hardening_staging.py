"""Security Hardening V1: file staging and bulk-inbox boundary (remote uploads, SFTP inbox)."""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from pados.enterprise.classification import DataClassification
from pados.identity import fs_security
from pados.remote import staging as staging_module
from pados.remote.staging import (
    BulkInbox,
    StagedFile,
    StagingArea,
    StagingError,
    StagingQuota,
    StagingQuotaExceeded,
    StagingState,
    validate_upload_name,
)


def _area(tmp_path: Path) -> StagingArea:
    return StagingArea(tmp_path / "staging",
                       project_ceiling=lambda pid: DataClassification.CONFIDENTIAL if pid == "proj" else None)


@pytest.mark.parametrize("name", [
    "..", "...", "a/../b", "..\\x", "/abs.txt", "\\\\server\\share\\x", "C:x.txt", "file.txt:ads",
    "CON", "aux.txt", "LPT1", ".hidden", "-rf", " lead.txt", "x" * 201, "a\nb.txt", "a\x00b",
])
def test_upload_names_are_plain_file_names_only(name: str) -> None:
    with pytest.raises(StagingError):
        validate_upload_name(name)


def test_staged_content_never_lands_under_the_client_chosen_name(tmp_path: Path) -> None:
    area = _area(tmp_path)
    staged = area.stage(project_id="proj", actor_id="a", name="report.md", content=b"x", classification="internal")
    stored = sorted(p.name for p in (tmp_path / "staging" / staged.staged_id).iterdir())
    assert stored == ["content.bin", "record.json"]
    assert area.get("../../etc/passwd") is None and area.get(staged.staged_id + "/..") is None
    assert staged.state is StagingState.STAGED


def test_executable_and_over_ceiling_uploads_are_quarantined_not_usable(tmp_path: Path) -> None:
    area = _area(tmp_path)
    exe = area.stage(project_id="proj", actor_id="a", name="setup.PS1", content=b"x", classification="public")
    hot = area.stage(project_id="proj", actor_id="a", name="a.txt", content=b"x", classification="restricted")
    assert exe.state is StagingState.QUARANTINED and hot.state is StagingState.QUARANTINED
    with pytest.raises(StagingError, match="PROJECT_NOT_REGISTERED"):
        area.stage(project_id="other", actor_id="a", name="a.txt", content=b"x", classification="public")


def test_bulk_inbox_symlink_swapped_in_after_the_check_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIXED: lstat/resolve checks were followed by a path-based read (TOCTOU symlink swap)."""
    private = tmp_path / "home-base-private.txt"
    private.write_text("operator-only material", encoding="utf-8")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    dropped = inbox / "report.txt"
    dropped.write_text("dropped by the external transport", encoding="utf-8")
    try:
        (tmp_path / "probe-link").symlink_to(private)
    except OSError:
        pytest.skip("symlink creation not permitted on this host")

    base = type(Path())

    class SwapAfterResolve(base):  # type: ignore[valid-type, misc]
        """Emulates the transport user replacing the file between check and use."""

        def resolve(self, strict: bool = False) -> Any:
            resolved = super().resolve(strict)
            if self.name == "report.txt" and not self.is_symlink():
                self.unlink()
                self.symlink_to(private)
            return resolved

    monkeypatch.setattr(staging_module, "Path", SwapAfterResolve)
    bulk = BulkInbox(inbox, _area(tmp_path))
    with pytest.raises(StagingError) as raised:
        bulk.register(project_id="proj", actor_id="sftp", name="report.txt", classification="internal")
    assert raised.value.code in {"INBOX_FILE_NOT_REGULAR", "INBOX_FILE_CHANGED"}
    secret_digest = hashlib.sha256(private.read_bytes()).hexdigest()
    records = list((tmp_path / "staging").glob("*/record.json"))
    assert not any(secret_digest in record.read_text(encoding="utf-8") for record in records)


def test_bulk_inbox_rejects_directories_symlinks_and_missing_files(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "dir.txt").mkdir()
    bulk = BulkInbox(inbox, _area(tmp_path))
    with pytest.raises(StagingError, match="INBOX_FILE_NOT_REGULAR"):
        bulk.register(project_id="proj", actor_id="a", name="dir.txt", classification="internal")
    with pytest.raises(StagingError, match="INBOX_FILE_NOT_FOUND"):
        bulk.register(project_id="proj", actor_id="a", name="missing.txt", classification="internal")
    (inbox / "ok.txt").write_bytes(b"fine")
    staged = bulk.register(project_id="proj", actor_id="a", name="ok.txt", classification="internal")
    assert staged.sha256 == hashlib.sha256(b"fine").hexdigest()


def test_staged_documents_belong_to_this_account_only_also_in_an_open_folder(tmp_path: Path) -> None:
    (tmp_path / "staging").mkdir()  # made before, with the rights of its parent
    staged = _area(tmp_path).stage(project_id="proj", actor_id="a", name="a.md", content=b"x", classification="internal")
    folder = tmp_path / "staging" / staged.staged_id
    assert fs_security.problem(folder) is None
    new = StagingArea(tmp_path / "new", project_ceiling=lambda _: DataClassification.INTERNAL)
    assert fs_security.problem(new.root) is None


def _stage(area: StagingArea, content: bytes, actor: str = "owner") -> StagedFile:
    return area.stage(project_id="proj", actor_id=actor, name="a.txt", content=content, classification="INTERNAL")


def test_the_staging_area_has_a_quota_for_each_actor_and_for_all(tmp_path: Path) -> None:
    area = StagingArea(tmp_path / "staging", project_ceiling=lambda _: DataClassification.INTERNAL,
                       quota=StagingQuota(actor_files=3, actor_bytes=10, total_bytes=15))
    _stage(area, b"12345678")
    with pytest.raises(StagingQuotaExceeded, match="UPLOAD_QUOTA_EXCEEDED"):
        _stage(area, b"123")
    _stage(area, b"1")
    _stage(area, b"2")
    with pytest.raises(StagingQuotaExceeded, match="UPLOAD_QUOTA_EXCEEDED"):
        _stage(area, b"")
    with pytest.raises(StagingQuotaExceeded, match="STAGING_AREA_FULL"):
        _stage(area, b"123456", actor="other")
    assert len(list((tmp_path / "staging").iterdir())) == 3


def test_the_same_bytes_are_stored_once_and_survive_the_removal_of_one_upload(tmp_path: Path) -> None:
    area = _area(tmp_path)
    first, second = _stage(area, b"same bytes"), _stage(area, b"same bytes", actor="other")
    stored = [tmp_path / "staging" / item.staged_id / "content.bin" for item in (first, second)]
    assert os.path.samefile(*stored)
    shutil.rmtree(stored[0].parent)
    assert area.verify(second.staged_id) and stored[1].read_bytes() == b"same bytes"


def test_a_changed_copy_is_not_reused_for_the_same_digest(tmp_path: Path) -> None:
    area = _area(tmp_path)
    first = _stage(area, b"same bytes")
    (tmp_path / "staging" / first.staged_id / "content.bin").write_bytes(b"other bytes")
    second = _stage(area, b"same bytes")
    assert area.verify(second.staged_id)


def test_an_upload_that_stops_half_way_leaves_no_record_and_is_removed_later(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    area = _area(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
        with pytest.raises(OSError, match="disk"):
            _stage(area, b"x")
    root = tmp_path / "staging"
    assert list(root.iterdir()) == []
    old, new = root / f".upload-{'a' * 20}", root / f".inbox-{'b' * 20}"
    for folder in (old, new):
        folder.mkdir()
    interrupted, complete = root / f"stg-{'c' * 20}", root / _stage(area, b"kept").staged_id
    interrupted.mkdir()
    (interrupted / "content.bin").write_bytes(b"half a removal")
    for folder in (old, interrupted, complete):
        os.utime(folder, (1, 1))
    _area(tmp_path)
    assert not old.exists() and not interrupted.exists()
    assert new.exists() and complete.exists()
