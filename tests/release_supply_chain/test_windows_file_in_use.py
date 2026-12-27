# SPDX-License-Identifier: AGPL-3.0-only
"""A program of Windows or a virus scanner reads a file of PADOS that was written a moment ago. It lets others read, delete and rename the
file, but not write it. That is no damage: the check waits, and then it says that the file is in use."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psutil
import pytest

from tests.install.test_delete_in_use import Holder, hold
from tests.release_supply_chain import windows_program
from tests.release_supply_chain.test_windows_setup_runs import SYSTEM, Installation, _sound, answering, guard, made, pytestmark, setups

__all__ = ["answering", "guard", "hold", "made", "pytestmark", "setups"]  # fixtures of the other module
GENERIC_READ, READ, DELETE, OPEN_EXISTING = 0x80000000, 1, 4, 3
LIKE_A_READER_OF_WINDOWS = READ | DELETE
WAITED, WAITED_BY_SETUP = 9.0, 29.0  # seconds; a start has no window yet and tries for ten, the setup shows its progress and tries for thirty


@contextmanager
def _held(path: Path, share: int) -> Iterator[None]:
    import _winapi

    handle = _winapi.CreateFile(str(path), GENERIC_READ, share, 0, OPEN_EXISTING, 0, 0)
    try:
        yield
    finally:
        _winapi.CloseHandle(handle)


@pytest.fixture
def program(setups: dict[str, Path], tmp_path: Path) -> Path:
    return Path(shutil.copytree(setups["1.0.0"].parent / "1.0.0" / "stage", tmp_path / "程式 with blanks"))


def _check(program: Path, *words: str) -> subprocess.CompletedProcess[bytes]:
    """With ``--flush`` from a copy outside the folder, as the setup does: a program that runs cannot be opened for writing."""
    if "--flush" not in words:
        return windows_program.run(program / "pados-run.exe", *words, "--json", seconds=120)
    own = Path(shutil.copy(program / "pados-run.exe", program.parent / "own.exe"))
    return windows_program.run(own, "--root", str(program), *words, "--json", seconds=120)


@pytest.mark.parametrize(("share", "options"), [(LIKE_A_READER_OF_WINDOWS, ["--flush"]), (0, ["--flush"]), (0, [])])
def test_the_check_waits_for_a_file_that_is_in_use_for_a_moment(program: Path, share: int, options: list[str]) -> None:
    holding = threading.Event()

    def hold() -> None:
        with _held(program / "node" / "version.txt", share):
            holding.set()
            time.sleep(3)

    holder = threading.Thread(target=hold)
    holder.start()
    assert holding.wait(10)
    done = _check(program, "check", *options)
    holder.join()
    assert done.returncode == 0, done.stdout.decode()


@pytest.mark.parametrize(("share", "words"), [(LIKE_A_READER_OF_WINDOWS, ["check", "--flush"]), (0, ["start"]), (0, ["status"]), (0, ["stop"])])
def test_a_file_that_stays_in_use_is_not_called_damaged(program: Path, share: int, words: list[str]) -> None:
    began = time.monotonic()
    with _held(program / "node" / "version.txt", share):
        done = _check(program, *words)
    answer = json.loads(done.stdout)
    assert (done.returncode, answer["code"], answer["file"]) == (40, "FILE_IN_USE", "node\\version.txt")
    assert time.monotonic() - began >= (WAITED_BY_SETUP if "--flush" in words else WAITED) and b"mode=" not in done.stdout
    assert not re.search("damaged|損壞|setup program|安裝程式", answer["cause"]), answer["cause"]
    assert not re.search("did not start|沒有啟動", answer["cause"]) or words[0] not in {"status", "stop"}, answer["cause"]
    assert windows_program.run(program / "pados-run.exe", "check").returncode == 0


def test_a_file_that_nobody_may_read_is_still_unreadable_at_once(program: Path) -> None:
    (program / "node" / "version.txt").unlink()
    (program / "node" / "version.txt").mkdir()  # refused with "access denied", and no waiting helps
    began = time.monotonic()
    done = windows_program.run(program / "pados-run.exe", "check", "--json")
    assert json.loads(done.stdout)["code"] == "FILE_UNREADABLE" and time.monotonic() - began < WAITED


@pytest.mark.parametrize("cause", ["held", "missing"])
def test_the_report_for_the_setup_says_whether_a_file_was_in_use(program: Path, tmp_path: Path, cause: str) -> None:
    """The setup says something else when a folder is not there or a disk is full."""
    report, own = tmp_path / "report.txt", Path(shutil.copy(program / "pados-run.exe", tmp_path / "own.exe"))
    if cause == "held":
        shutil.copytree(program, program / "new-0a1b2c3d")
    with _held(program / "node" / "version.txt", LIKE_A_READER_OF_WINDOWS):
        done = windows_program.run(own, "--root", str(program), "--report", str(report), "switch", "new-0a1b2c3d", seconds=180)
    code, name = report.read_text(encoding="utf-16").splitlines()
    assert done.returncode == 46 and (code, name) == (("FILE_IN_USE", "node") if cause == "held" else ("NOT_SWITCHED", "new-0a1b2c3d"))


def _hold_new_file(one: Installation, seconds: float, ended: threading.Event) -> threading.Thread:
    """Takes a file of the new version as soon as it is there with its full size, as a reader of Windows does."""
    size = (one.program / "node" / "version.txt").stat().st_size

    def hold() -> None:
        while not ended.is_set():
            for path in one.program.glob("new-*/node/version.txt"):
                try:
                    if path.stat().st_size == size:
                        with _held(path, LIKE_A_READER_OF_WINDOWS):
                            ended.wait(seconds)
                            return
                except OSError:  # the setup still writes it
                    continue
            time.sleep(0.0005)

    holder = threading.Thread(target=hold)
    holder.start()
    return holder


@pytest.mark.parametrize("seconds", [4, 25, 120])
def test_the_setup_waits_for_a_reader_of_its_new_file_or_says_that_it_is_in_use(made: Installation, seconds: int) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    ended = threading.Event()
    holder = _hold_new_file(made, seconds, ended)
    began = time.monotonic()
    code = made.install("2.0.0")
    took = time.monotonic() - began
    ended.set()
    holder.join()
    if seconds < 30:
        assert code == 0 and took >= seconds - 1 and made.versions() == {"2.0.0"} and _sound(made.program), made.reason(9)
        return
    said = made.reason(9)
    assert code == 2 and made.versions() == {"1.0.0"} and _sound(made.program) and not (made.program / "setup.pending").exists()
    assert "node\\version.txt" in said and re.search("in use|using|正在使用", said) and "SHA-256" not in said, said
    assert made.install("2.0.0") == 0 and made.versions() == {"2.0.0"} and _sound(made.program), made.reason(9)


def test_the_setup_waits_as_long_for_a_file_of_the_version_before(made: Installation) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    free = threading.Event()

    def hold() -> None:
        with _held(made.program / "node" / "version.txt", LIKE_A_READER_OF_WINDOWS):
            while not (made.program / "setup.pending").exists() and not free.is_set():
                time.sleep(0.005)
            free.wait(20)

    holder = threading.Thread(target=hold)
    holder.start()
    code = made.install("2.0.0")
    free.set()
    holder.join()
    assert code == 0 and made.versions() == {"2.0.0"} and _sound(made.program), made.reason(9)


def test_an_exchange_that_can_neither_be_finished_nor_taken_back_is_not_called_unchanged(made: Installation) -> None:
    """A file of the version before stops it, and one of the new version, which is in its place already, stops the way back."""
    assert made.install("1.0.0") == 0, made.reason()
    new, ended = made.program / "cli" / "version.txt", threading.Event()

    def hold() -> None:
        while not ended.is_set():
            with contextlib.suppress(OSError):  # its folder moves at this moment
                if new.read_text(encoding="ascii") == "2.0.0":
                    with _held(new, LIKE_A_READER_OF_WINDOWS):
                        ended.wait(300)
                        return
            time.sleep(0.2)

    holder = threading.Thread(target=hold)
    with _held(made.program / "postgres" / "version.txt", LIKE_A_READER_OF_WINDOWS):
        holder.start()
        code = made.install("2.0.0")
    ended.set()
    holder.join()
    said = made.reason(9)
    assert code == 2 and (made.program / "setup.pending").exists(), said
    assert re.search("not finished|尚未完成", said) and not re.search("still there|仍然存在|nothing was changed|沒有做任何更改", said), said
    assert (made.program / "cli.old").is_dir() and "cli.old" not in said, "the version before comes back from there: nobody may delete it"
    assert windows_program.run(made.program / "PADOS.exe", "check", "--quiet").returncode == 0  # the next start takes it back
    assert made.versions() == {"1.0.0"} and _sound(made.program) and not (made.program / "setup.pending").exists()
    assert made.install("2.0.0") == 0 and made.versions() == {"2.0.0"}, made.reason(9)


def _refuse_files_in_new_folders(one: Installation) -> None:
    """Every setup can make its folder, and no file in it: as with a file name that this disk does not take, or a program that forbids it."""
    everyone = "*S-1-1-0"
    subprocess.run([str(SYSTEM / "icacls.exe"), str(one.program), "/deny", f"{everyone}:(CI)(IO)(WD)"], check=True, capture_output=True)


def test_a_copy_that_fails_every_time_leaves_no_more_than_one_folder(made: Installation) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    _refuse_files_in_new_folders(made)
    names = set()
    for _ in range(3):
        assert made.install("2.0.0") == 2 and made.versions() == {"1.0.0"}, made.reason(9)
        names |= {path.name for path in made.program.glob("new-*")}
    assert len(names) == 1 and _sound(made.program), names
    subprocess.run([str(SYSTEM / "icacls.exe"), str(made.program), "/remove:d", "*S-1-1-0"], check=True, capture_output=True)
    assert made.install("2.0.0") == 0 and not list(made.program.glob("new-*")), made.reason(9)


NEEDED = r"(?:Needed|需要)[:：] ?(\d+) MB"


def _install_with_free(one: Installation, monkeypatch: pytest.MonkeyPatch, megabytes: int) -> tuple[int, str]:
    monkeypatch.setenv("PADOS_TEST_FREE_MB", str(megabytes))
    before = len(one.reason(1000))
    code = one.install("2.0.0")
    monkeypatch.delenv("PADOS_TEST_FREE_MB")
    return code, one.reason(1000)[before:]


@pytest.mark.parametrize("before", [True, False])
def test_a_disk_without_enough_space_is_named_before_anything_changes(made: Installation, monkeypatch: pytest.MonkeyPatch, before: bool) -> None:
    if before:
        assert made.install("1.0.0") == 0, made.reason()
    there = sorted(made.program.rglob("*"))
    code, said = _install_with_free(made, monkeypatch, 3)
    needed = re.search(NEEDED, said)
    assert code == 2 and needed and re.search(r"(?:Free|可用)[:：] ?3 MB", said) and re.search("nothing was changed|沒有做任何更改", said), said
    assert sorted(made.program.rglob("*")) == there and made.program.exists() == made.registered() == before
    assert _install_with_free(made, monkeypatch, int(needed[1]) - 1)[0] == 2
    assert _install_with_free(made, monkeypatch, int(needed[1])) == (0, "") and made.versions() == {"2.0.0"}


def test_a_very_large_disk_is_not_called_full(made: Installation, monkeypatch: pytest.MonkeyPatch) -> None:
    """More MB than a number of 32 bits holds: a share of the network can say that."""
    assert _install_with_free(made, monkeypatch, 3_000_000_000) == (0, "") and made.versions() == {"2.0.0"}


def _leftover_of_the_same_setup(one: Installation, version: str) -> Path:
    """The unfinished copy of a setup that was killed or refused. The next run of the same setup finds it."""
    stage = one.setups[version].parent / version / "stage"
    folder = one.program / f"new-{hashlib.sha256((stage / 'pados-files.txt').read_bytes()).hexdigest()[:8]}"
    return Path(shutil.copytree(stage, folder))


@pytest.mark.parametrize(("name", "how"), [("node/version.txt", "data"), ("node/version.txt", "open"), ("PADOS.exe", "image")])
def test_a_leftover_that_is_in_use_does_not_stop_the_same_setup(made: Installation, hold: Holder, name: str, how: str) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    leftover = _leftover_of_the_same_setup(made, "2.0.0")
    hold(leftover / name, how, 300)
    assert made.install("2.0.0") == 0 and made.versions() == {"2.0.0"} and _sound(made.program), made.reason(9)
    assert [path.name for path in made.program.glob("new-*")] == [leftover.name] and str(leftover) in made.reason(9), made.reason(9)


def test_a_leftover_that_nobody_uses_is_used_again(made: Installation) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    _leftover_of_the_same_setup(made, "2.0.0")
    assert made.install("2.0.0") == 0 and _sound(made.program) and not list(made.program.glob("new-*")), made.reason(9)


@pytest.mark.parametrize(("name", "how"), [("node/version.txt", "open"), ("PADOS.exe", "image"), ("pados.ico", "open")])
def test_the_uninstaller_looks_at_every_file_before_it_removes_the_first(made: Installation, hold: Holder, name: str, how: str) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    hold(made.program / name, how, 45)
    began = time.monotonic()
    assert made.uninstall_as_windows_does() == 2 and time.monotonic() - began >= WAITED_BY_SETUP
    said = made.reason(9)
    log = (made.program / "pados-start.log").read_text(encoding="utf-8", errors="replace")
    assert "FILE_IN_USE" in log and "NOT_FINISHED" not in log, log
    assert name.replace("/", "\\") in said and re.search("Nothing of the program was removed|程式沒有移除任何部分", said), said
    assert made.versions() == {"1.0.0"} and _sound(made.program) and made.registered() and made.menu.is_dir()
    time.sleep(max(0.0, 46 - (time.monotonic() - began)))
    assert made.uninstall_as_windows_does() == 0 and not made.program.exists() and not made.registered(), made.reason(9)


@pytest.mark.parametrize(("name", "how"), [("node/version.txt", "open"), ("PADOS.exe", "image"), ("uninstall.exe", "image")])
def test_the_uninstaller_waits_longer_than_ten_seconds(made: Installation, hold: Holder, name: str, how: str) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    hold(made.program / name, how, 16)
    assert made.uninstall_as_windows_does() == 0 and not made.program.exists() and not made.registered(), made.reason(9)


def _taken_after_the_look(one: Installation, hold: Holder, names: tuple[str, ...], seconds: float) -> int:
    """The uninstaller stands still from the end of its look until other programs have taken the files. The look lasts until then because
    another file is in use."""
    copy = one.log.parent / "Un.exe"
    shutil.copyfile(one.program / "uninstall.exe", copy)
    with _held(one.program / "pados.ico", 0):
        running = psutil.Popen(f'"{copy}" /S _?={one.program}', env=one.environment())
        ends, looks = time.monotonic() + 60, []
        while not looks and time.monotonic() < ends:
            with contextlib.suppress(psutil.Error):
                looks = [child for child in running.children() if "unused" in child.cmdline()]
        assert looks
        running.suspend()
    try:
        looks[0].wait(60)
        for name in names:
            hold(one.program / name, "open", seconds)
    finally:
        running.resume()
    return int(running.wait(120))


@pytest.mark.parametrize("names", [("LICENSE", "node/version.txt"), ("LICENSE",), ("node/version.txt",)])
def test_a_file_that_is_taken_after_the_look_is_waited_for(made: Installation, hold: Holder, names: tuple[str, ...]) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    assert _taken_after_the_look(made, hold, names, 6) == 0, made.reason(9)
    assert not made.program.exists() and not made.registered()


@pytest.fixture
def filled(made: Installation, answering: dict[str, Path]) -> Installation:
    """Installed, with data, and PADOS answers."""
    made.setups = answering
    assert made.install("4.0.0") == 0, made.reason()
    (made.home / "config").mkdir(parents=True)
    (made.home / "config" / "pados.env").touch()
    return made


@pytest.mark.parametrize(("name", "how"), [("node/version.txt", "open"), ("LICENSE", "open"), ("PADOS.exe", "image")])
def test_a_program_file_in_use_keeps_the_data_too(filled: Installation, hold: Holder, name: str, how: str) -> None:
    """Also the deletion of the data was asked for: refused is refused, and nothing at all is lost. PADOS cannot start meanwhile."""
    words = {"STAND_IN": "delete all", "TEST_HOME": str(filled.home)}
    codes: list[int] = []
    hold(filled.program / name, how, 300)
    uninstalling = threading.Thread(target=lambda: codes.append(filled.uninstall_as_windows_does("/DELETEDATA=yes", **words)))
    uninstalling.start()
    time.sleep(15)  # it has stopped PADOS, and waits for the file
    start = _check(filled.program, "start")
    assert uninstalling.is_alive() and start.returncode == 43, start.stdout.decode()
    uninstalling.join()
    said = filled.reason(9)
    assert codes == [2] and (filled.home / "config" / "pados.env").is_file(), said
    assert filled.versions() == {"4.0.0"} and _sound(filled.program) and filled.registered() and filled.menu.is_dir()
    assert re.search("Nothing of the program was removed|程式沒有移除任何部分", said) and re.search("data is not affected|資料沒有受到影響", said), said


def test_after_the_release_a_second_try_deletes_the_program_and_the_data(filled: Installation) -> None:
    words = {"STAND_IN": "delete all", "TEST_HOME": str(filled.home)}
    with _held(filled.program / "node" / "version.txt", READ):
        assert filled.uninstall_as_windows_does("/DELETEDATA=yes", **words) == 2 and filled.home.is_dir(), filled.reason(9)
    assert filled.uninstall_as_windows_does("/DELETEDATA=yes", **words) == 0, filled.reason(9)
    assert not filled.home.exists() and not filled.program.exists() and not filled.registered()


@pytest.mark.parametrize("how", ["data", "a scanner"])
def test_a_use_that_lets_the_uninstaller_delete_is_not_waited_for(made: Installation, hold: Holder, how: str) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    hold(made.program / "node" / "version.txt", how, 300)
    began = time.monotonic()
    assert made.uninstall_as_windows_does() == 0 and time.monotonic() - began < 25, made.reason(9)


def test_a_file_of_the_owner_in_the_program_folder_does_not_stop_the_uninstaller(made: Installation, hold: Holder) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    (made.program / "letter.txt").write_text("mine", encoding="ascii")
    hold(made.program / "letter.txt", "open", 300)
    assert made.uninstall_as_windows_does() == 0 and [path.name for path in made.program.iterdir()] == ["letter.txt"], made.reason(9)


def test_an_entry_of_the_start_menu_that_nobody_can_read_for_a_moment_goes_too(made: Installation) -> None:
    """Whose it is cannot be seen while a program has it for itself alone."""
    assert made.install("1.0.0") == 0, made.reason()
    taken, entry = threading.Event(), made.menu / "PADOS.lnk"

    def hold() -> None:
        with _held(entry, 0):
            taken.set()
            time.sleep(12)

    holder = threading.Thread(target=hold)
    holder.start()
    assert taken.wait(10) and made.uninstall_as_windows_does() == 0, made.reason(9)
    holder.join()
    assert not made.menu.exists() and not made.registered()


def test_an_upgrade_keeps_the_start_with_windows_when_its_entry_is_held_as_the_setup_begins(made: Installation) -> None:
    """The setup asks at its begin whether there is one, and writes it at its end, when it can be read again."""
    assert made.install("1.0.0", None, "/AUTOSTART=yes") == 0 and made.autostart.is_file(), made.reason()
    taken, ended, seen = threading.Event(), threading.Event(), []

    def hold() -> None:
        with _held(made.autostart, 0):
            taken.set()
            while not seen and not ended.is_set():
                seen.extend(made.program.glob("new-*"))
                time.sleep(0.001)

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert taken.wait(10) and made.install("2.0.0") == 0, made.reason(9)
    finally:
        ended.set()
        holder.join()
    assert seen and made.versions() == {"2.0.0"} and made.autostart.is_file() and not made.reason(), made.reason(9)
    assert made.uninstall() == 0 and not made.autostart.exists()


@pytest.mark.parametrize("seconds", [16, 300])
def test_the_setup_waits_for_the_uninstaller_that_it_writes_over(made: Installation, hold: Holder, seconds: int) -> None:
    assert made.install("1.0.0") == 0, made.reason()
    hold(made.program / "uninstall.exe", "image", seconds)
    code, said = made.install("2.0.0"), made.reason(9)
    if seconds < 30:
        assert code == 0 and made.versions() == {"2.0.0"}, said
        return
    assert code == 2 and made.versions() == {"1.0.0"} and _sound(made.program) and not (made.program / "setup.pending").exists(), said
    assert "uninstall.exe" in said and re.search("is using|正在使用", said) and not re.search("disk full|磁碟是否已滿", said), said


@pytest.mark.parametrize("before", ["", "part"])
def test_data_in_use_is_not_called_deleted(made: Installation, answering: dict[str, Path], before: str) -> None:
    made.setups = answering
    assert made.install("4.0.0") == 0, made.reason()
    (made.home / "config").mkdir(parents=True)
    (made.home / "config" / "pados.env").touch()
    for how in filter(None, (before, "in use")):
        code = made.uninstall_as_windows_does("/DELETEDATA=yes", STAND_IN=f"delete {how}", TEST_HOME=str(made.home))
    said = made.reason(5)
    assert code == 2 and made.versions() == {"4.0.0"} and made.registered()
    assert re.search("Only a part|只刪除了一部分" if before else "nothing was deleted|沒有刪除任何內容", said), said
