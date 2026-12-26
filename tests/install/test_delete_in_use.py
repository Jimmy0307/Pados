# SPDX-License-Identifier: AGPL-3.0-only
"""``delete-data`` while another program uses a file of the data: nothing is deleted, or the answer says that only a part is."""
from __future__ import annotations

import argparse
import itertools
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from pados.install import desktop, desktop_data, desktop_texts, in_use
from pados.install.home import config_file
from tests.install.test_desktop_data import YES, Scripted, _made, program

__all__ = ["program"]  # a fixture of the other module
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the way Windows shares files")
_LIBRARY = ("import ctypes, sys, time; from ctypes import c_void_p as p; k = ctypes.windll.kernel32;"
            "k.CreateFileW.restype = k.CreateFileMappingW.restype = k.MapViewOfFile.restype = p;")
_MAP = ("file = p(k.CreateFileW(sys.argv[1], -2147483648, 7, None, 3, 0, None));"
        "section = p(k.CreateFileMappingW(file, None, {kind}, 0, 0, None)); view = p(k.MapViewOfFile(section, 4, 0, 0, 0));"
        "k.CloseHandle(section); k.CloseHandle(file); good = view.value;")
_OPEN = "good = p(k.CreateFileW(sys.argv[1], -2147483648, {share}, None, 3, 0, None)).value not in (None, p(-1).value);"
HOW = {"open": _OPEN.format(share=3), "a scanner": _OPEN.format(share=5), "image": _MAP.format(kind=0x1000002), "data": _MAP.format(kind=2)}
Holder = Callable[[Path, str, float], None]


@pytest.fixture
def hold() -> Iterator[Holder]:
    """Another program that uses the file for so many seconds, open or only in its memory with every handle closed."""
    programs: list[subprocess.Popen[bytes]] = []

    def start(path: Path, how: str, seconds: float) -> None:
        code = _LIBRARY + HOW[how] + "print('held' if good else 'not held', flush=True); time.sleep(float(sys.argv[2]))"
        one = subprocess.Popen([sys._base_executable, "-I", "-c", code, str(path), str(seconds)], stdout=subprocess.PIPE)  # type: ignore[attr-defined]
        programs.append(one)
        assert one.stdout is not None and one.stdout.readline().strip() == b"held"

    yield start
    for one in programs:
        one.kill()
        one.communicate()


def _filled(home: Path) -> Path:
    """Data with a real program in it, as the runtime copy has many."""
    _made(home)
    used = home / "runtime" / "1" / "tool.exe"
    used.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys._base_executable), used)  # type: ignore[attr-defined]
    return used


def _files(home: Path) -> dict[str, int]:
    return {path.relative_to(home).as_posix(): path.stat().st_size for path in home.rglob("*") if path.is_file() and path.name != "desktop.stop"}


def _main(program: Scripted, monkeypatch: pytest.MonkeyPatch, *options: str) -> int:
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    return desktop.main(["delete-data", "--yes", *options])


@pytest.mark.parametrize("how", ["open", "image"])
def test_nothing_is_deleted_while_a_file_is_in_use(program: Scripted, hold: Holder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                                   how: str) -> None:
    used = _filled(program.home())
    before = _files(program.home())
    monkeypatch.setattr(desktop_data, "WAIT_SECONDS", 1.0)
    hold(used, how, 60)
    assert _main(program, monkeypatch, "--json") == 9
    answer = json.loads(capsys.readouterr().out)
    assert (answer["status"], answer["code"], answer["detail"]) == ("IN_USE", "FILE_IN_USE", "runtime/1/tool.exe")
    assert {name: size for name, size in _files(program.home()).items() if name in before} == before


@pytest.mark.parametrize("how", ["open", "image"])
def test_it_waits_for_a_file_that_is_in_use_for_a_moment(program: Scripted, hold: Holder, how: str) -> None:
    used, began = _filled(program.home()), time.monotonic()
    hold(used, how, 3)
    assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED"
    assert not program.home().exists() and time.monotonic() - began >= 2


@pytest.mark.parametrize("how", ["data", "a scanner"])
def test_a_use_that_does_not_stop_a_deletion_is_not_waited_for(program: Scripted, hold: Holder, how: str) -> None:
    home = program.home()
    _filled(home)
    hold(config_file(home), how, 60)
    began = time.monotonic()
    assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED" and time.monotonic() - began < 20


def test_a_folder_that_is_the_working_folder_of_a_program_counts_too(program: Scripted, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _filled(program.home()).parent
    monkeypatch.setattr(desktop_data, "WAIT_SECONDS", 0.5)
    inside = subprocess.Popen([sys._base_executable, "-I", "-c", "print('in', flush=True); input()"], cwd=folder,  # type: ignore[attr-defined]
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert inside.stdout is not None and inside.stdout.readline().strip() == b"in"
        with pytest.raises(desktop_data.DataInUse):
            desktop.cmd_delete_data(program, YES)
        assert config_file(program.home()).is_file()
    finally:
        inside.kill()
        inside.communicate()


def test_what_the_owner_keeps_beside_the_data_is_no_obstacle(program: Scripted, hold: Holder) -> None:
    home = program.home()
    _filled(home)
    (home / "models").mkdir(exist_ok=True)
    shutil.copyfile(sys._base_executable, home / "models" / "mine.exe")  # type: ignore[attr-defined]
    hold(home / "models" / "mine.exe", "open", 60)
    began = time.monotonic()
    assert desktop.cmd_delete_data(program, YES)["left"] == ["models"] and time.monotonic() - began < 20


def test_a_file_that_is_taken_after_the_look_is_called_a_part(program: Scripted, hold: Holder, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    used = _filled(program.home())
    real = desktop_data.forget_keys

    def taken_now(home: Path) -> None:
        real(home)
        hold(used, "image", 60)

    monkeypatch.setattr(desktop_data, "forget_keys", taken_now)
    assert _main(program, monkeypatch, "--json") == 4
    answer = json.loads(capsys.readouterr().out)
    assert (answer["status"], answer["code"]) == ("FAILED", "DATA_PARTLY_DELETED") and "tool.exe" in answer["detail"]
    assert not config_file(program.home()).exists() and used.exists()


def test_a_second_try_finishes(program: Scripted, monkeypatch: pytest.MonkeyPatch) -> None:
    used = _filled(program.home())
    with monkeypatch.context() as broken:
        def refused(folder: Path) -> None:
            raise PermissionError(13, "Permission denied", str(used), 5)

        broken.setattr(desktop_data, "_delete_what_pados_made", refused)
        with pytest.raises(desktop_data.PartlyDeleted):
            desktop.cmd_delete_data(program, YES)
    assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED" and not program.home().exists()


def test_no_name_of_a_python_error_is_the_answer(program: Scripted, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _filled(program.home())

    def refused(home: Path) -> list[str]:
        raise PermissionError(13, "Permission denied", str(config_file(home)), 5)

    monkeypatch.setattr(desktop_data, "delete", refused)
    assert _main(program, monkeypatch, "--json") == 4
    answer = json.loads(capsys.readouterr().out)
    assert (answer["code"], answer["detail"]) == ("DATA_NOT_DELETED", "pados.env")


@pytest.mark.parametrize("language", [0, 1])
@pytest.mark.parametrize(("code", "words"), [("FILE_IN_USE", "Nothing was deleted|沒有刪除任何"), ("DATA_PARTLY_DELETED", "Only a part|只刪除了一部分"),
                                             ("DATA_NOT_DELETED", "Nothing was deleted|沒有刪除任何")])
def test_a_person_is_told_in_words(program: Scripted, monkeypatch: pytest.MonkeyPatch, language: int, code: str, words: str) -> None:
    said: list[str] = []
    monkeypatch.setattr(desktop_texts, "_language", lambda: language)
    monkeypatch.setattr(desktop_texts, "_box", lambda text, flags: said.append(text) or 1)

    def refused(program: object, options: argparse.Namespace) -> dict[str, str]:
        raise desktop.DesktopError(code, "runtime/1/tool.exe")

    monkeypatch.setattr(desktop, "COMMANDS", {**desktop.COMMANDS, "delete-data": refused})
    _main(program, monkeypatch)
    assert len(said) == 1 and words.split("|")[language] in said[0] and "runtime/1/tool.exe" in said[0]
    said.clear()
    _main(program, monkeypatch, "--quiet")
    assert not said


def _junction(at: Path, target: Path) -> None:
    import _winapi

    at.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(target), str(at))


def test_what_a_junction_points_to_is_not_looked_at_and_stays(program: Scripted, hold: Holder, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = program.home()
    _filled(home)
    letter = tmp_path / "of the person" / "inner" / "letter.txt"
    letter.parent.mkdir(parents=True)
    letter.write_text("mine", encoding="ascii")
    _junction(home / "factory-work" / "task" / "link", letter.parents[1])
    hold(letter, "open", 60)
    monkeypatch.setattr(desktop_data, "WAIT_SECONDS", 1.0)
    assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED"
    assert not home.exists() and letter.read_text(encoding="ascii") == "mine"


def test_junctions_to_the_folder_itself_are_looked_at_once(tmp_path: Path) -> None:
    top = tmp_path / "top"
    (top / "folder").mkdir(parents=True)
    (top / "folder" / "file.txt").touch()
    links = [top / "one", top / "two", top / "folder" / "three"]
    for link in links:
        _junction(link, top)
    looked_at = sorted(path for path, _ in itertools.islice(in_use._everything(top), 100))
    assert looked_at == sorted(map(str, [top, top / "folder", top / "folder" / "file.txt", *links]))


def test_the_look_changes_nothing_and_leaves_nothing_open(tmp_path: Path) -> None:
    path = tmp_path / "tool.exe"
    shutil.copyfile(sys._base_executable, path)  # type: ignore[attr-defined]
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    assert in_use.first([tmp_path]) is None and (path.read_bytes(), path.stat().st_mtime_ns) == before
    path.unlink()
