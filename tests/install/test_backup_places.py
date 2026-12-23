# SPDX-License-Identifier: AGPL-3.0-only
"""Which stored paths follow the files of a backup, also from one kind of computer to another."""
from __future__ import annotations

from pathlib import Path

import pytest

from pados.install import backup_places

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
    "D:\\work\\mine", "/home/a/pados/data/artifacts-old/x", "C:\\Users\\a\\PADOS\\data\\workspace\\not-restored",
    "/home/a/pados/data/artifacts/../../secret", "relative/path"])
def test_every_other_path_stays_as_it_is(files: Path, stored: str) -> None:
    assert backup_places.moved(stored, [WINDOWS, LINUX], files) is None


@pytest.mark.parametrize("change", [{"was": "relative"}, {"folder": "../up"}, {"folder": "/abs"}, {"folder": "a\\b"}, {"store": "x"}])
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
