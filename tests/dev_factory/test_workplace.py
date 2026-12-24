# SPDX-License-Identifier: AGPL-3.0-only
"""The working folder of a sandboxed program, and taking away what a hostile one leaves in it."""
from __future__ import annotations

import ctypes
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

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


def _deep(top: Path, levels: int) -> None:
    """Pieces of 500 folders, each hung below the next. A program in the sandbox can do the same."""
    long, last = "\\\\?\\" if sys.platform == "win32" else "", ""
    pieces = top.parent / f"{top.name}-pieces"
    pieces.mkdir(parents=True)
    for number in range(levels // 500):
        here = first = f"{long}{pieces}{os.sep}{number}"
        os.mkdir(here)
        for _ in range(499):
            here += f"{os.sep}d"
            os.mkdir(here)
        if last:
            os.rename(last, f"{here}{os.sep}d")
        last = first
    os.rename(last, f"{long}{top}")
    pieces.rmdir()


def test_six_thousand_folders_in_each_other_are_removed(tmp_path: Path) -> None:
    _deep(tmp_path / "work-1", 6000)
    remove_tree(tmp_path / "work-1")
    assert not (tmp_path / "work-1").exists()


def test_every_try_leaves_less_and_a_deep_folder_does_not_keep_the_others(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    area = tmp_path / "area"
    _deep(area / "work-0", 6000)  # the first by name
    for number in range(1, 4):
        (area / f"work-{number}").mkdir()
        _hostile(area / f"work-{number}")
    monkeypatch.setattr(workplace, "REMOVE_SECONDS", 0.4)
    with working_folder(area, timeout=1) as work:
        assert {item.name for item in area.iterdir() if item.is_dir()} <= {"work-0", work.name}
    for _ in range(100):
        with working_folder(area, timeout=1):
            pass
    assert not (area / "work-0").exists()


def test_an_area_behind_a_link_is_cleaned_like_any_other(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    create_link_or_skip(tmp_path / "real", tmp_path / "area", directory=True)
    with working_folder(tmp_path / "area", timeout=1) as work:
        _hostile(work)
    assert [item for item in (tmp_path / "real").iterdir() if item.is_dir()] == []


def test_a_temporary_folder_of_the_sandbox_has_an_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with workplace.temporary_folder(tmp_path) as folder:
        _hostile(folder)
    assert not folder.exists()
    monkeypatch.setattr(workplace, "remove_tree", _denied)
    with workplace.temporary_folder(tmp_path) as folder:
        pass
    assert folder.exists()  # it goes with the working folder


@pytest.mark.skipif(sys.platform != "win32", reason="files that are open while they are deleted")
def test_a_file_that_waits_for_another_program_is_tried_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deleted in the old way while a program has it open, it keeps its name and can not be opened any more."""
    from pados.dev_factory.sandbox import remove_windows as on_windows

    (tmp_path / "left").mkdir()
    for name in ("open", "other"):
        (tmp_path / "left" / name).write_text("x", encoding="utf-8")
    place = f"\\??\\{tmp_path / 'left' / 'open'}".encode("utf-16-le")
    tries: list[bytes] = []
    real = on_windows._Removal._remove

    def _counted(self: Any, name: bytes, below: int, depth: int) -> None:
        tries.append(name)
        real(self, name, below, depth)

    monkeypatch.setattr(on_windows._Removal, "_remove", _counted)
    with on_windows._handle(place, None, on_windows._DELETE | on_windows._READ_ATTRIBUTES) as held:
        with on_windows._handle(b"", held, on_windows._DELETE) as second:
            how = ctypes.c_int(1)
            assert on_windows._api().SetFileInformationByHandle(second, 4, ctypes.byref(how), 1)
        with pytest.raises(OSError, match="NT_C0000056"):
            remove_tree(tmp_path / "left", seconds=5)
        assert len(tries) == 2 and [item.name for item in (tmp_path / "left").iterdir()] == ["open"]
    remove_tree(tmp_path / "left")
    assert not (tmp_path / "left").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="access lists of Windows")
def test_the_refusal_is_the_problem_that_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder closed against its owner is not only "not empty"."""
    from pados.dev_factory.sandbox import remove_windows as on_windows

    (tmp_path / "left" / "closed").mkdir(parents=True)
    (tmp_path / "left" / "closed" / "x").write_text("x", encoding="utf-8")
    real, entered = on_windows._entered, list[int]()

    def _closed(handle: int) -> Any:
        entered.append(handle)
        if len(entered) == 2:  # the first is the folder itself
            raise PermissionError("refused")
        return real(handle)

    monkeypatch.setattr(on_windows, "_entered", _closed)
    with pytest.raises(PermissionError, match="refused"):
        remove_tree(tmp_path / "left")


@linux
def test_pipes_and_sockets_are_removed_without_being_opened(tmp_path: Path) -> None:
    (tmp_path / "left").mkdir()
    if sys.platform != "win32":
        os.mkfifo(tmp_path / "left" / "pipe")
    remove_tree(tmp_path / "left")
    assert not (tmp_path / "left").exists()


def _denied(*_: object, **__: object) -> None:
    raise PermissionError("denied")


def _stuck(area: Path, number: int) -> None:
    for item in range(number):
        (area / f"work-{item}").mkdir(parents=True)
        (area / f"work-{item}" / "x").write_text("x", encoding="utf-8")


def test_what_can_not_be_removed_does_not_stop_the_next_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stuck(tmp_path / "area", workplace.LEFT_MAX - 1)
    monkeypatch.setattr(workplace, "remove_tree", _denied)
    with working_folder(tmp_path / "area", timeout=1) as work:
        assert list(work.iterdir()) == []
    with session._place(tmp_path / "area") as work:
        assert list(work.iterdir()) == []


def test_many_folders_that_stay_are_a_closed_code_with_the_full_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stuck(tmp_path / "area", workplace.LEFT_MAX + 1)
    monkeypatch.setattr(workplace, "remove_tree", _denied)
    where = str(tmp_path / "area" / "work-0")
    with pytest.raises(LeftoverStays), working_folder(tmp_path / "area", timeout=1):
        pytest.fail("ran")
    with pytest.raises(ToolRefused, match="LANGUAGE_SERVER_LEFTOVER_STAYS") as refused, session._place(tmp_path / "area"):
        pytest.fail("ran")
    with pytest.raises(sandboxed.NotRun, match="PROJECT_CHECK_LEFTOVER_STAYS") as not_run, sandboxed._place(tmp_path / "area"):
        pytest.fail("ran")
    assert refused.value.where == where == not_run.value.detail


def test_a_removal_has_an_end_when_folders_never_do(tmp_path: Path) -> None:
    _stuck(tmp_path, 1)
    with pytest.raises(TimeoutError):
        remove_tree(tmp_path / "work-0", seconds=-1)


# Started beside the removal, as a sandbox that outlived a killed PADOS: exchanges folders and links to somebody's folder for ever.
_EXCHANGER = """
import ctypes, os, sys
victim, places, windows = sys.argv[1], sys.argv[2:], sys.platform == "win32"
if windows:
    import _winapi
for place in places:
    for i in range(100):
        os.makedirs(f"{place}/d{i}/photos")
        for name in ("letter.txt", "photos/a.jpg"):
            open(f"{place}/d{i}/{name}", "w").close()
        _winapi.CreateJunction(victim, os.path.abspath(f"{place}/l{i}")) if windows else os.symlink(victim, f"{place}/l{i}")
libc = None if windows else ctypes.CDLL(None)
folders = [] if windows else [os.open(place, os.O_RDONLY) for place in places]
print("ready", flush=True)
while True:
    for i in range(100):
        for folder in folders:
            libc.renameat2(folder, b"d%d" % i, folder, b"l%d" % i, 2)
        for place in places if windows else ():
            for old, new in ((f"d{i}", "t"), (f"l{i}", f"d{i}"), ("t", f"l{i}")):
                try:
                    os.rename(f"{place}/{old}", f"{place}/{new}")
                except OSError:
                    pass
"""


@pytest.mark.parametrize("place", [session._place, sandboxed._place], ids=["language-server", "project-check"])
def test_a_program_that_exchanges_folders_for_links_reaches_nothing_outside(tmp_path: Path, place: Callable[[Path], Any]) -> None:
    private = tmp_path / "private"
    (private / "photos").mkdir(parents=True)
    for name in ("letter.txt", "photos/a.jpg"):
        (private / name).write_text("mine", encoding="utf-8")
    if sys.platform != "win32":
        os.chmod(private / "photos", 0o750)
        os.chmod(private, 0o750)

    def _state() -> list[tuple[str, int]]:
        return sorted((str(item), item.stat().st_mode) for item in (private, *private.rglob("*")))

    before, stopped = _state(), 0
    for number in range(4):
        tree = tmp_path / "area" / f"work-{number}" / "tree"
        (tree / "r").mkdir(parents=True)
        with subprocess.Popen([sys.executable, "-I", "-c", _EXCHANGER, str(private), str(tree), str(tree / "r")],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as program:
            try:
                assert program.stdout is not None and program.stdout.readline().strip() == b"ready"
                try:
                    with place(tmp_path / "area") as work:
                        assert list(work.iterdir()) == []
                except (ToolRefused, sandboxed.NotRun):
                    stopped += 1
            finally:
                program.kill()
        assert _state() == before
    assert stopped == 0
    with place(tmp_path / "area") as work:  # and when it has ended, all of it goes
        assert [item for item in (tmp_path / "area").iterdir() if item.is_dir()] == [work]


def test_a_result_is_kept_when_only_the_cleaning_after_it_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run is over and its answer is good; the next run tries again and says it when it still fails."""
    with working_folder(tmp_path / "area", timeout=1) as work:
        (work / "x").write_text("x", encoding="utf-8")
        monkeypatch.setattr(workplace, "remove_tree", _denied)
    assert (work / "x").exists()


def test_two_runs_do_not_share_an_area(tmp_path: Path) -> None:
    with working_folder(tmp_path / "area", timeout=1), pytest.raises(StoreLockTimeout), working_folder(tmp_path / "area", timeout=0.1):
        pytest.fail("ran")


@pytest.mark.skipif(sys.platform != "win32", reason="access lists of Windows")
def test_folders_closed_with_an_access_list_are_removed_and_nothing_behind_a_link_is_changed(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir()
    (private / "mine.txt").write_text("mine", encoding="utf-8")
    inner = tmp_path / "left" / "closed"
    inner.mkdir(parents=True)
    create_link_or_skip(private, inner / "link", directory=True)
    (inner / "file.txt").write_text("x", encoding="utf-8")
    icacls = os.path.join(os.environ["SYSTEMROOT"], "System32", "icacls.exe")

    def _list(path: Path) -> bytes:
        return subprocess.run([icacls, str(path)], capture_output=True, check=True).stdout

    before = _list(private), _list(private / "mine.txt")
    subprocess.run([icacls, str(inner / "file.txt"), "/deny", "*S-1-1-0:F"], capture_output=True, check=True)
    subprocess.run([icacls, str(inner), "/inheritance:r", "/deny", "*S-1-1-0:(OI)(CI)F"], capture_output=True, check=True)
    with pytest.raises(PermissionError):
        os.listdir(inner)
    remove_tree(tmp_path / "left")
    assert not (tmp_path / "left").exists() and (_list(private), _list(private / "mine.txt")) == before
