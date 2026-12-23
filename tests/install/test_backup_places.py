# SPDX-License-Identifier: AGPL-3.0-only
"""Which stored paths follow the files of a backup, also from one kind of computer to another."""
from __future__ import annotations

from pathlib import Path

import pytest

from pados.install import backup_encrypted, backup_places, backup_targets

WINDOWS = {"was": "C:\\Users\\a\\PADOS\\data\\workspace", "store": "projects", "folder": "."}
LINUX = {"was": "/home/a/pados/data/artifacts", "store": "artifacts", "folder": "."}


@pytest.fixture
def files(tmp_path: Path) -> Path:
    (tmp_path / "projects" / "plan-1").mkdir(parents=True)
    (tmp_path / "artifacts" / "job").mkdir(parents=True)
    (tmp_path / "artifacts" / "job" / "out.txt").touch()
    return tmp_path


def test_a_path_of_either_kind_of_computer_names_the_restored_file(files: Path) -> None:
    places = [WINDOWS, LINUX]
    assert backup_places.moved("c:\\users\\A\\pados\\data\\workspace\\plan-1", places, files) == str(files / "projects" / "plan-1")
    assert backup_places.moved("C:/Users/a/PADOS/data/workspace/plan-1", places, files) == (files / "projects" / "plan-1").as_posix()
    assert backup_places.moved("/home/a/pados/data/artifacts/job/out.txt", places, files) == (
        files / "artifacts" / "job" / "out.txt").as_posix()


@pytest.mark.parametrize("stored", [
    "D:\\work\\mine", "/home/a/pados/data/artifacts-old/x", "/home/a/pados/data/artifacts/../../secret", "relative/path"])
def test_every_other_path_stays_as_it_is(files: Path, stored: str) -> None:
    assert backup_places.moved(stored, [WINDOWS, LINUX], files) is None


def test_a_path_of_a_saved_store_never_goes_on_naming_the_original(files: Path) -> None:
    """An empty project folder leaves no file in a backup; the restored project must not work in the live one."""
    assert backup_places.moved(WINDOWS["was"] + "\\empty", [WINDOWS], files) == str(files / "projects" / "empty")


@pytest.mark.parametrize("change", [
    {"was": "relative"}, {"was": "/a\nPADOS_X=1"}, {"folder": "../up"}, {"folder": "/abs"}, {"folder": "a\\b"}, {"store": "x"},
    {"folder": "D:/existing"}, {"folder": "D:"}, {"folder": "a:stream"}, {"folder": "//server/share"}, {"folder": "a\nPADOS_X=1"}])
def test_an_unsafe_recorded_place_is_refused(change: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        backup_places.checked_places({"places": {"projects": {**WINDOWS, **change}}})
    assert backup_places.checked_places({}) == {}  # an older backup


def test_a_store_inside_another_keeps_its_own_setting(tmp_path: Path) -> None:
    outer, inner = tmp_path / "w", tmp_path / "w" / "artifacts"
    places = backup_places.places_of({"projects": outer, "artifacts": inner, "corpus-objects": tmp_path / "gone"}, {"projects": outer})
    assert places["artifacts"] == {"was": str(inner), "store": "projects", "folder": "artifacts"} and "corpus-objects" not in places
    chosen = backup_places.settings_for({"operational": "a_r"}, {"places": places}, tmp_path / "back")
    assert chosen["PADOS_ARTIFACT_ROOT"] == str(tmp_path / "back" / "projects" / "artifacts")
    assert chosen["PADOS_DB_NAME"] == chosen["PADOS_OPERATIONAL_DATABASE_NAME"] == "a_r"


def test_the_longest_accepted_database_name_can_be_restored() -> None:
    corpus = "p" * 56 + "_corpus"  # what `pados init --db-name` makes of its longest name
    names = {backup_targets.restored_name(name, "r1") for name in (corpus, "q" * 63, "p" * 56 + "_corpuz")}
    assert len(names) == 3 and all(backup_targets.NAME.fullmatch(name) and name.endswith("_r1") for name in names)
    assert backup_targets.restored_name("pados", "r1") == "pados_r1"


def test_a_file_system_without_hard_links_also_never_replaces_a_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsupported(*_: object) -> None:
        raise PermissionError

    monkeypatch.setattr(backup_encrypted.os, "name", "posix")
    monkeypatch.setattr(backup_encrypted.os, "link", unsupported, raising=False)
    partial, target = tmp_path / "partial", tmp_path / "mine"
    partial.write_bytes(b"new")
    backup_encrypted._publish(partial, target)
    assert target.read_bytes() == b"new" and not partial.exists()
    partial.write_bytes(b"other")
    with pytest.raises(FileExistsError):
        backup_encrypted._publish(partial, target)
    assert target.read_bytes() == b"new"
