# SPDX-License-Identifier: AGPL-3.0-only
"""The working folder of a sandboxed program, and taking away what a hostile one leaves in it."""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest
from windows_links import create_link_or_skip

from pados.connectivity.storage import StoreLockTimeout
from pados.dev_factory.project_checks import sandboxed
from pados.dev_factory.sandbox import workplace
from pados.dev_factory.sandbox.workplace import LeftoverStays, remove_tree, working_folder
from pados.packs.language_servers import session
from pados.work_kinds.contract import ToolRefused

linux = pytest.mark.skipif(sys.platform == "win32", reason="Linux names and permissions")


def _hostile(work: Path) -> None:
    """What the reviewer's server left: a read-only file, and a folder nobody may enter."""
    (work / "deep" / "er").mkdir(parents=True)
    (work / "deep" / "er" / "keep.txt").write_text("x", encoding="utf-8")
    os.chmod(work / "deep" / "er" / "keep.txt", stat.S_IREAD)
    if sys.platform != "win32":
        os.chmod(work / "deep" / "er", 0)
        os.chmod(work / "deep", 0)


def test_every_run_has_a_new_empty_folder_and_nothing_stays(tmp_path: Path) -> None:
    seen = []
    for _ in range(2):
        with working_folder(tmp_path / "area", timeout=1) as work:
            assert list(work.iterdir()) == []
            seen.append(work)
            _hostile(work)
        assert [item.name for item in (tmp_path / "area").iterdir() if item.is_dir()] == []
    assert seen[0] != seen[1]


def test_what_an_interrupted_run_left_is_removed_before_the_next(tmp_path: Path) -> None:
    area = tmp_path / "area"
    for name in ("work", "work-0123abcd"):  # "work" is what older versions used
        (area / name).mkdir(parents=True)
        _hostile(area / name)
    (area / "copies").mkdir()
    with working_folder(area, timeout=1) as work:
        assert {item.name for item in area.iterdir() if item.is_dir()} == {"copies", work.name}


def test_a_link_is_removed_and_never_followed(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir()
    (private / "mine.txt").write_text("mine", encoding="utf-8")
    before = os.stat(private / "mine.txt").st_mode
    (tmp_path / "left" / "sub").mkdir(parents=True)
    for place in (tmp_path / "left" / "link", tmp_path / "left" / "sub" / "link"):
        create_link_or_skip(private, place, directory=True)
    remove_tree(tmp_path / "left")
    assert not (tmp_path / "left").exists() and (private / "mine.txt").read_text(encoding="utf-8") == "mine"
    assert os.stat(private / "mine.txt").st_mode == before


def test_a_working_folder_that_became_a_link_is_only_unlinked(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir()
    (private / "mine.txt").write_text("mine", encoding="utf-8")
    create_link_or_skip(private, tmp_path / "work-1", directory=True)
    remove_tree(tmp_path / "work-1")
    assert not os.path.lexists(tmp_path / "work-1") and (private / "mine.txt").exists()


def test_folders_too_deep_for_a_path_or_for_recursion_are_removed(tmp_path: Path) -> None:
    top = tmp_path / "deep"
    top.mkdir()
    long = "\\\\?\\" if sys.platform == "win32" else ""
    if sys.platform == "win32":
        here = f"{long}{top}"
        for _ in range(130):
            here += "\\" + "d" * 200
            os.mkdir(here)
    else:
        back = os.open(".", os.O_RDONLY)
        try:
            os.chdir(top)
            for _ in range(3000):
                os.mkdir("d" * 20)
                os.chdir("d" * 20)
        finally:
            os.fchdir(back)
            os.close(back)
    remove_tree(top)
    assert not top.exists()


@linux
def test_pipes_and_sockets_are_removed_without_being_opened(tmp_path: Path) -> None:
    (tmp_path / "left").mkdir()
    if sys.platform != "win32":
        os.mkfifo(tmp_path / "left" / "pipe")
    remove_tree(tmp_path / "left")
    assert not (tmp_path / "left").exists()


def test_what_can_not_be_removed_is_a_closed_code_and_not_an_exception_of_the_system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "area" / "work-1").mkdir(parents=True)
    (tmp_path / "area" / "work-1" / "x").write_text("x", encoding="utf-8")

    def _denied(*_: object, **__: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(workplace.os, "unlink", _denied)
    with pytest.raises(LeftoverStays), working_folder(tmp_path / "area", timeout=1):
        pytest.fail("ran")
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_LEFTOVER_STAYS"), session._place(tmp_path / "area"):
        pytest.fail("ran")
    with pytest.raises(sandboxed.NotRun, match="PROJECT_CHECK_LEFTOVER_STAYS"), sandboxed._place(tmp_path / "area"):
        pytest.fail("ran")


def test_a_result_is_kept_when_only_the_cleaning_after_it_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run is over and its answer is good; the next run tries again and says it when it still fails."""
    def _denied(*_: object, **__: object) -> None:
        raise PermissionError("denied")

    with working_folder(tmp_path / "area", timeout=1) as work:
        (work / "x").write_text("x", encoding="utf-8")
        monkeypatch.setattr(workplace.os, "unlink", _denied)
    assert (work / "x").exists()


def test_two_runs_do_not_share_an_area(tmp_path: Path) -> None:
    with working_folder(tmp_path / "area", timeout=1), pytest.raises(StoreLockTimeout), working_folder(tmp_path / "area", timeout=0.1):
        pytest.fail("ran")
