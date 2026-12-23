# SPDX-License-Identifier: AGPL-3.0-only
"""What an export may touch in a folder it shares with a person's own notes."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from pados.control.product_errors import ProductControlError
from pados.vault import archive, folder
from pados.vault.notes import NoteField, Record, parse
from pados.vault.snapshot import Snapshot

PROJECT = "11111111-2222-4333-8444-555555555555"
KEY = "memory:aaaaaaaa-0000-4000-8000-000000000001"


def snapshot(*texts: str, name: str = "示範 11111111") -> Snapshot:
    records = tuple(Record(key=f"memory:aaaaaaaa-0000-4000-8000-00000000000{number}", kind="memory", folder="Memory",
                           title=f"記憶 {number}", state="CANDIDATE", fields=(NoteField("text", "Text", text),))
                    for number, text in enumerate(texts, 1))
    return Snapshot(PROJECT, name, records, {"documents": 0})


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "日記.md").write_text("我的日記", encoding="utf-8")
    return root.resolve()


def note(vault: Path, number: int = 1) -> Path:
    return vault / "PADOS" / "示範 11111111" / "Memory" / f"記憶 {number} aaaaaaaa.md"


def files(vault: Path) -> dict[str, bytes]:
    return {path.relative_to(vault).as_posix(): path.read_bytes() for path in vault.rglob("*") if path.is_file()}


def edit(path: Path, old: str, new: str) -> None:
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_the_first_export_writes_and_the_second_changes_nothing(vault: Path) -> None:
    first = folder.export(vault, snapshot("一", "二"))
    assert (first.written, first.unchanged, first.skipped) == (2, 0, ())
    before = files(vault)
    second = folder.export(vault, snapshot("一", "二"))
    assert (second.written, second.unchanged) == (0, 2)
    after = files(vault)
    assert {key: value for key, value in after.items() if not key.endswith(".json")} == {
        key: value for key, value in before.items() if not key.endswith(".json")}
    assert not [name for name in after if "tmp" in name] and after["日記.md"] == "我的日記".encode()


def test_a_persons_text_below_the_marker_survives_an_update(vault: Path) -> None:
    folder.export(vault, snapshot("舊"))
    note(vault).write_text(note(vault).read_text(encoding="utf-8") + "\n我的想法 [[日記]]\n", encoding="utf-8")
    assert folder.export(vault, snapshot("新")).written == 1
    text = note(vault).read_text(encoding="utf-8")
    assert "新" in text and "舊" not in text and text.endswith("\n我的想法 [[日記]]\n")


def test_an_edited_note_is_kept_until_its_edit_was_taken(vault: Path) -> None:
    folder.export(vault, snapshot("舊"))
    edit(note(vault), "舊", "我改的")
    report = folder.export(vault, snapshot("新"))
    assert [(item.reason, item.path) for item in report.skipped] == [
        ("EDITED", note(vault).relative_to(vault).as_posix())] and "我改的" in note(vault).read_text(encoding="utf-8")
    parsed = parse(note(vault).read_text(encoding="utf-8"))
    assert parsed is not None
    assert folder.export(vault, snapshot("新"), taken={KEY: parsed.region_hash}).written == 1
    assert "新" in note(vault).read_text(encoding="utf-8")


def test_a_file_pados_did_not_write_is_never_replaced(vault: Path) -> None:
    note(vault).parent.mkdir(parents=True)
    note(vault).write_text("別人的檔案", encoding="utf-8")
    for _ in range(2):
        report = folder.export(vault, snapshot("一"))
        assert [item.reason for item in report.skipped] == ["NOT_WRITTEN_BY_PADOS"]
    assert note(vault).read_text(encoding="utf-8") == "別人的檔案"


def test_an_obsolete_note_goes_only_when_nobody_touched_it(vault: Path) -> None:
    folder.export(vault, snapshot("一", "二", "三"))
    edit(note(vault, 2), "二", "改")
    note(vault, 3).write_text(note(vault, 3).read_text(encoding="utf-8") + "\n留著\n", encoding="utf-8")
    report = folder.export(vault, snapshot())
    assert report.removed == 1 and len(report.skipped) == 2
    assert not note(vault, 1).exists() and note(vault, 2).exists() and note(vault, 3).exists()


def test_a_note_a_person_deleted_is_written_again(vault: Path) -> None:
    folder.export(vault, snapshot("一"))
    note(vault).unlink()
    assert folder.export(vault, snapshot("一")).written == 1 and note(vault).exists()


def test_an_export_that_stopped_half_way_is_finished(vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.export(vault, snapshot("一", "二"))
    real, calls = folder._write, []

    def stops(root: Path, relative: str, content: str) -> None:
        calls.append(relative)
        if len(calls) == 3:  # the list, the first note, then the disk is full
            raise OSError("disk full")
        real(root, relative, content)

    with monkeypatch.context() as patched:
        patched.setattr(folder, "_write", stops)
        with pytest.raises(OSError, match="disk full"):
            folder.export(vault, snapshot("一 新", "二 新", "三 新"))
    report = folder.export(vault, snapshot("一 新", "二 新", "三 新"))
    assert report.skipped == () and (report.written, report.unchanged) == (2, 1)


def test_the_folder_keeps_its_name_when_the_project_is_renamed(vault: Path) -> None:
    folder.export(vault, snapshot("一"))
    assert folder.export(vault, snapshot("一", name="新名字 11111111")).folder == "PADOS/示範 11111111"
    assert [item.name for item in (vault / "PADOS").iterdir()] == ["示範 11111111"]


@pytest.mark.parametrize("path", ["日記.md", "PADOS/示範 11111111/../../日記.md", "PADOS/other/x.md", "../x.md"])
def test_a_list_that_names_a_foreign_path_is_refused(vault: Path, path: str) -> None:
    folder.export(vault, snapshot("一"))
    manifest = note(vault).parents[1] / ".pados-export.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["entries"][KEY]["path"] = path
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProductControlError, match="VAULT_LIST_DAMAGED"):
        folder.export(vault, snapshot())
    assert (vault / "日記.md").read_text(encoding="utf-8") == "我的日記"


def test_a_zip_unpacked_into_a_vault_is_continued_by_the_export(vault: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(archive.build(snapshot("一")))) as made:
        assert all(name.startswith("PADOS/") and ".." not in name for name in made.namelist())
        made.extractall(vault)
    report = folder.export(vault, snapshot("二"))
    assert (report.written, report.skipped) == (1, ()) and "二" in note(vault).read_text(encoding="utf-8")


def test_a_note_saved_while_the_export_runs_is_not_lost(vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.export(vault, snapshot("一"))
    real = folder._write

    def saved_meanwhile(root: Path, relative: str, content: str) -> None:
        real(root, relative, content)
        if relative.endswith(".json"):
            edit(note(vault), "一", "剛存的")

    with monkeypatch.context() as patched:
        patched.setattr(folder, "_write", saved_meanwhile)
        report = folder.export(vault, snapshot("二"))
    assert (report.written, [item.reason for item in report.skipped]) == (0, ["EDITED"])
    assert "剛存的" in note(vault).read_text(encoding="utf-8")
    assert [item.reason for item in folder.export(vault, snapshot("二")).skipped] == ["EDITED"]


def test_a_note_edited_while_it_is_being_retired_is_not_removed(vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.export(vault, snapshot("一", "二"))
    real = folder._write

    def saved_meanwhile(root: Path, relative: str, content: str) -> None:
        real(root, relative, content)
        if relative.endswith(".json"):
            edit(note(vault, 2), "二", "剛存的")

    with monkeypatch.context() as patched:
        patched.setattr(folder, "_write", saved_meanwhile)
        report = folder.export(vault, snapshot("一"))
    assert (report.removed, [item.reason for item in report.skipped]) == (0, ["EDITED"])
    assert "剛存的" in note(vault, 2).read_text(encoding="utf-8")
    assert [item.reason for item in folder.export(vault, snapshot("一")).skipped] == ["EDITED"]


def test_an_unreadable_file_that_appears_during_the_export_is_not_replaced(
        vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = folder._write

    def appears(root: Path, relative: str, content: str) -> None:
        real(root, relative, content)
        if relative.endswith(".json") and not note(vault).exists():
            note(vault).parent.mkdir(parents=True, exist_ok=True)
            note(vault).write_bytes(b"\xff\xfe not UTF-8")

    with monkeypatch.context() as patched:
        patched.setattr(folder, "_write", appears)
        assert folder.export(vault, snapshot("一")).written == 0
    assert note(vault).read_bytes() == b"\xff\xfe not UTF-8"
