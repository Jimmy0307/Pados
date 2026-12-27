# SPDX-License-Identifier: AGPL-3.0-only
"""The real setup program and uninstaller when something is in the way: a held file, what an earlier run left, a junction, and a damaged
PADOS that still runs."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO

import psutil
import pytest

from tests.install.privileges import rights_count
from tests.release_supply_chain import windows_program
from tests.release_supply_chain.test_windows_setup_runs import (
    FOLDERS,
    SYSTEM,
    UNINSTALL,
    Installation,
    _sound,
    answering,
    guard,
    made,
    pytestmark,
    setups,
)

__all__ = ["answering", "guard", "made", "pytestmark", "setups"]  # fixtures of the other module


@pytest.fixture
def one(made: Installation) -> Iterator[Installation]:
    assert made.install("1.0.0") == 0, made.reason()
    yield made


def _release_later(path: Path, seconds: float) -> threading.Thread:
    handle = path.open("rb")

    def close() -> None:
        time.sleep(seconds)
        handle.close()

    thread = threading.Thread(target=close)
    thread.start()
    return thread


def test_leftovers_of_an_earlier_upgrade_never_replace_the_version_that_works(one: Installation) -> None:
    for name in ("cli", "package", "postgres"):
        (one.program / f"{name}.old").mkdir()
        (one.program / f"{name}.old" / "version.txt").write_text("stale", encoding="ascii")
    with (one.program / "node" / "version.txt").open("rb"):
        assert one.install("2.0.0") == 2 and "node" in one.reason()
    assert one.versions() == {"1.0.0"} and _sound(one.program)
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"} and _sound(one.program)


def test_a_setup_that_is_killed_while_it_switches_leaves_a_version_that_starts(one: Installation) -> None:
    for _ in range(6):
        running = subprocess.Popen(f'"{one.setups["2.0.0"]}" /S /APPID={one.app} /HOME={one.home} /D={one.program}', env=one.environment())
        while running.poll() is None and not (one.program / "setup.pending").exists():
            time.sleep(0.0005)
        for process in (*psutil.Process(running.pid).children(recursive=True), running) if running.poll() is None else ():
            with contextlib.suppress(psutil.NoSuchProcess, ProcessLookupError):  # it was just finished
                process.kill()
        running.wait()
        assert windows_program.run(one.program / "PADOS.exe", "check", "--quiet").returncode == 0
        assert one.versions() in ({"1.0.0"}, {"2.0.0"}) and _sound(one.program)
        if one.versions() == {"2.0.0"}:
            assert one.install("1.0.0") == 0
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"}


# The uninstaller looks at the files of the program before it removes the first, and not at this one. Held, it leaves a program without its folders,
# which cannot answer any more.
NOT_LOOKED_AT = "pados-start.log"
SINGLE = ["pados.ico", "pados-files.txt", "pados-start.log", "install.txt", "install.txt.new", "uninstall.exe"]


def _hold(one: Installation, name: str) -> BinaryIO:
    if not (one.program / name).exists():
        (one.program / name).touch()
    return (one.program / name).open("rb")


@pytest.mark.parametrize("name", ["node/version.txt", *SINGLE])
def test_a_file_that_is_held_for_a_moment_does_not_stay_after_an_uninstallation(one: Installation, name: str) -> None:
    """A file of the program holds everything up from the start. The others are held until everything else is gone and two seconds more, so that
    the speed of the computer does not matter."""
    handle, others = _hold(one, name), [one.program / part for part in ("package", "cli", "postgres")]
    looked_at_first = name in {"node/version.txt", "pados.ico", "pados-files.txt"}

    def release() -> None:
        ends = time.monotonic() + (12 if looked_at_first else 120)
        while any(path.exists() for path in others) and time.monotonic() < ends:
            time.sleep(0.05)
        kept.append(all(path.exists() for path in others))
        time.sleep(2)
        handle.close()

    kept: list[bool] = []
    waiting = threading.Thread(target=release)
    waiting.start()
    code = one.uninstall_as_windows_does()
    waiting.join()
    assert kept == [looked_at_first]
    assert code == 0 and not one.program.exists() and not one.registered(), one.reason()
    assert one.install("2.0.0") == 0, one.reason()


@pytest.mark.parametrize("name", SINGLE)
def test_a_single_file_that_stays_is_named_and_a_second_start_finishes(one: Installation, name: str) -> None:
    with _hold(one, name):
        assert one.uninstall_as_windows_does() == 2 and re.search(f"[:：] ?{re.escape(name)}$", one.reason(5), re.MULTILINE), one.reason(5)
        assert one.registered() and (one.program / "uninstall.exe").is_file() and (one.program / "install.txt").stat().st_size
    assert one.uninstall_as_windows_does() == 0 and not one.program.exists() and not one.registered(), one.reason()


def test_an_entry_for_the_start_of_windows_that_is_held_is_named(one: Installation) -> None:
    assert one.install("1.0.0", None, "/AUTOSTART=yes") == 0 and one.autostart.is_file()
    with one.autostart.open("rb"):
        assert one.uninstall() == 2 and one.autostart.name in one.reason(9) and one.registered()
    assert one.uninstall() == 0 and not one.autostart.exists()


def test_an_entry_for_the_start_of_windows_goes_last_and_only_when_it_starts_this_program(one: Installation) -> None:
    assert one.install("1.0.0", None, "/AUTOSTART=yes") == 0
    with (one.program / "LICENSE").open("rb"):
        assert one.uninstall() == 2 and one.autostart.is_file(), "the uninstallation was refused"
    other = f"$l = (New-Object -ComObject WScript.Shell).CreateShortcut('{one.autostart}'); $l.TargetPath = '{SYSTEM / 'cmd.exe'}'; $l.Save()"
    subprocess.run([str(SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe"), "-NoProfile", "-Command", other], check=True)
    assert one.uninstall() == 0 and one.autostart.is_file()


@pytest.mark.parametrize("name", ["LICENSE.old", "PADOS.exe.old"])
def test_a_file_of_the_version_before_is_checked_and_no_obstacle(one: Installation, name: str) -> None:
    with _hold(one, name):
        assert one.uninstall_as_windows_does() == 2 and name in one.reason(9)
    assert one.uninstall_as_windows_does() == 0 and not one.program.exists()
    one.program.mkdir()
    (one.program / name).touch()
    assert one.install("2.0.0") == 0, one.reason()


def test_a_folder_with_the_name_of_a_file_is_not_called_a_file_in_use(one: Installation) -> None:
    (one.program / "pados-start.log").unlink(missing_ok=True)
    (one.program / "pados-start.log").mkdir()
    (one.program / "pados-start.log" / "mine.txt").touch()
    assert one.uninstall_as_windows_does() == 2 and re.search("there is a folder|同名的資料夾", one.reason(9))
    assert (one.program / "pados-start.log" / "mine.txt").is_file()
    shutil.rmtree(one.program / "pados-start.log")
    assert one.uninstall_as_windows_does() == 0 and not one.program.exists()


GONE, PART, REST = "already been deleted|已依您的選擇刪除", "Only a part|只刪除了一部分", "earlier uninstallation|先前的解除安裝"
NOTHING, AWAY, MISSING = "No data was deleted|沒有刪除任何資料", "could not be reached|無法存取資料", "does not exist|不存在。如果"
KEYS, REST_AWAY = "keys that PADOS saved in Windows for it may still be|金鑰與密碼可能還在", "is not there now|現在不存在"
SAFE, KEPT, DELETE = "data is not affected|資料沒有受到影響", "so the data is kept|因此資料會保留", "/DELETEDATA=yes"


@pytest.fixture
def filled(made: Installation, answering: dict[str, Path]) -> Installation:
    """Installed, with data, and PADOS answers."""
    made.setups = answering
    assert made.install("4.0.0") == 0, made.reason()
    _fill(made)
    return made


def _fill(one: Installation) -> None:
    (one.home / "config").mkdir(parents=True, exist_ok=True)
    (one.home / "config" / "pados.env").touch()


def _delete(one: Installation, how: str, *options: str) -> tuple[int, str]:
    """The answer, and what this run wrote into the log."""
    before = len(one.reason(1000))
    code = one.uninstall_as_windows_does(*options, STAND_IN=f"delete {how}", TEST_HOME=str(one.home))
    return code, one.reason(1000)[before:]


@contextlib.contextmanager
def _held_after_the_look(one: Installation, name: str) -> Iterator[None]:
    """From the moment when the deletion of the data has begun; the stand-in then takes five seconds for the rest."""
    handles: list[BinaryIO] = []

    def take() -> None:
        ends = time.monotonic() + 120
        while (one.home / "config" / "pados.env").exists() and time.monotonic() < ends:
            time.sleep(0.02)
        handles.append(_hold(one, name))

    taking = threading.Thread(target=take)
    taking.start()
    try:
        yield
    finally:
        taking.join()
        for handle in handles:
            handle.close()


@contextlib.contextmanager
def _while_pados_is_asked(one: Installation, start: Callable[[], Callable[[], None]]) -> Iterator[None]:
    """``start`` runs after the first look of the uninstaller, when PADOS is asked to delete the data; what it returns runs at the end."""
    asked, ends = one.home.with_name(f"{one.home.name}.asked"), []

    def wait() -> None:
        last = time.monotonic() + 120
        while not asked.exists() and time.monotonic() < last:
            time.sleep(0.02)
        ends.append(start())

    waiting = threading.Thread(target=wait)
    waiting.start()
    try:
        yield
    finally:
        waiting.join()
        for end in ends:
            end()
        asked.unlink(missing_ok=True)


@pytest.mark.parametrize(("how", "state", "after"), [
    ("kept", SAFE, "The data is kept|但資料會保留"), ("broken", SAFE, KEPT), ("part", PART, REST), ("rest", GONE, "data was deleted|資料已刪除")])
def test_a_file_that_is_taken_during_the_deletion_is_found_before_anybody_says_removed(filled: Installation, how: str, state: str,
                                                                                      after: str) -> None:
    (filled.home / "models").mkdir()
    with _while_pados_is_asked(filled, lambda: _hold(filled, "node/version.txt").close):
        code, said = _delete(filled, f"slowly {how}", DELETE)
    assert code == 2 and re.search(state, said) and not re.search("removed now|現在會移除程式", said), said
    assert how == "part" or re.search("Nothing of the program was removed|程式沒有移除任何部分", said), said
    assert how != "part" or not re.search(REST, said), "it was this uninstallation, and it can be tried again"
    assert filled.versions() == {"4.0.0"} and _sound(filled.program) and filled.registered()
    code, said = _delete(filled, "kept" if how == "part" else how, DELETE)
    assert code == 3 and re.search(after, said) and not filled.registered(), said


def test_a_program_that_runs_after_the_deletion_does_not_make_the_data_a_part(filled: Installation) -> None:
    """All of the data is gone. Only the program stays, because something runs from its folder."""
    busy = filled.program / "node" / "busy.exe"

    def start() -> Callable[[], None]:
        shutil.copy(SYSTEM / "PING.EXE", busy)
        running = subprocess.Popen([str(busy), "-n", "300", "127.0.0.1"], stdout=subprocess.DEVNULL)

        def end() -> None:
            running.kill()
            running.wait()

        return end

    with _while_pados_is_asked(filled, start):
        code, said = _delete(filled, "slowly all", DELETE)
        assert code == 2 and not filled.home.exists() and re.search(GONE, said), said
        assert not re.search(f"could not be deleted completely|無法完全刪除|{PART}|{SAFE}", said), said
        code, said = _delete(filled, "all")
        assert code == 2 and re.search(GONE, said), "also the next one, which cannot stop it either"
    busy.unlink()
    code, said = _delete(filled, "all", DELETE)
    assert code == 0 and not said and not filled.program.exists() and not filled.registered(), said


@pytest.mark.parametrize("name", ["node/version.txt", "LICENSE", "PADOS.exe", "pados-run.exe", *SINGLE])
def test_after_the_data_was_deleted_nobody_says_that_it_is_there(filled: Installation, name: str) -> None:
    """Taken after the look that comes before the deletion: what is in use earlier keeps the data, too (test_windows_file_in_use.py)."""
    with _held_after_the_look(filled, name):
        code, said = _delete(filled, "slow", DELETE)
        assert code == 2 and not filled.home.exists() and re.search(GONE, said) and not re.search(f"{SAFE}|{KEPT}", said), said
        code, said = _delete(filled, "all")  # without the choice this time
        assert code == 2 and re.search(GONE, said) and not re.search(f"{SAFE}|{KEPT}", said), said
    code, said = _delete(filled, "all", DELETE)
    assert code == 0 and not said and not filled.program.exists() and not filled.registered(), said


def test_a_part_of_the_data_that_stays_is_called_a_part(filled: Installation) -> None:
    code, said = _delete(filled, "held", DELETE)
    assert code == 2 and not re.search(PART, said) and filled.versions() == {"4.0.0"}
    code, said = _delete(filled, "part", DELETE)
    assert code == 2 and re.search(PART, said) and str(filled.home) in said and filled.versions() == {"4.0.0"}, said
    code, said = _delete(filled, "part", DELETE)
    assert code == 2 and re.search(PART, said), "also the second time"
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, "part")
        assert code == 2 and re.search(REST, said) and not re.search(SAFE, said), said
        code, said = _delete(filled, "part", DELETE)
        assert code == 2 and re.search(REST, said) and not re.search(f"{SAFE}|{KEPT}", said), said
    code, said = _delete(filled, "part", DELETE)
    assert code == 3 and re.search(REST, said) and filled.home.exists() and not filled.registered(), said


def test_an_uninstaller_that_is_killed_during_the_deletion_leaves_the_truth(filled: Installation) -> None:
    line = f'"{filled.program}\\uninstall.exe" /S {DELETE} _?={filled.program}'
    running = subprocess.Popen(line, env={**filled.environment(), "STAND_IN": "delete slow", "TEST_HOME": str(filled.home)})
    ends = time.monotonic() + 120
    while (filled.home / "config" / "pados.env").exists() and time.monotonic() < ends:
        time.sleep(0.05)
    running.kill()
    running.wait()
    filled.home.mkdir(exist_ok=True)  # the rest, that nobody deleted
    time.sleep(6)  # the stand-in ends by itself
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, "part")
    assert code == 2 and re.search(REST, said) and not re.search(SAFE, said), said


def test_a_part_whose_rest_another_installation_uses_is_no_dead_end(filled: Installation) -> None:
    assert _delete(filled, "part", DELETE)[0] == 2
    code, said = _delete(filled, "kept", DELETE)
    assert code == 3 and re.search(REST, said) and not re.search(PART, said) and not filled.registered(), said


def test_the_rest_is_not_called_there_when_its_folder_is_gone(filled: Installation) -> None:
    assert _delete(filled, "part", DELETE)[0] == 2
    shutil.rmtree(filled.home)
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, "part")
    assert code == 2 and re.search("is not there now|現在不存在", said) and not re.search(f"still in the folder|其餘仍在|{SAFE}", said), said


def test_a_deletion_that_ended_before_its_first_file_is_not_called_a_part_when_the_folder_is_away(filled: Installation) -> None:
    """The note is written before PADOS is asked. Killed right after it, the data is complete, and then somebody renames the folder."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{UNINSTALL}\{filled.app}", 0, winreg.KEY_SET_VALUE) as entry:
        winreg.SetValueEx(entry, "DataDeleted", 0, winreg.REG_SZ, "part")
    filled.home.rename(filled.home.with_name("renamed"))
    code, said = _delete(filled, "all", DELETE)
    assert code == 3 and re.search("did not finish|沒有完成", said) and not re.search("deleted a part|一部分", said), said


def test_data_that_is_there_again_is_not_called_deleted(filled: Installation) -> None:
    assert _delete(filled, "part", DELETE)[0] == 2
    _fill(filled)
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, "held")
    assert code == 2 and re.search(SAFE, said) and not re.search(f"{REST}|{GONE}", said), said


@pytest.mark.parametrize("how", ["away", "all", "old"])
def test_a_data_folder_that_is_not_there_is_not_called_deleted(filled: Installation, how: str) -> None:
    filled.home.rename(filled.home.with_name("renamed"))
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, how, DELETE)
        assert code == 2 and re.search(AWAY if how == "away" else MISSING, said) and not re.search(f"{GONE}|{PART}|{REST}", said), said
        assert str(filled.home) in said and (how == "away" or re.search(KEYS, said)), said
    code, said = _delete(filled, how, DELETE)
    assert code == 3 and not filled.registered() and (how == "away" or re.search(KEYS, said)), said


def test_a_pados_that_was_never_started_is_removed_without_a_word_about_data(made: Installation, answering: dict[str, Path]) -> None:
    made.setups = answering
    assert made.install("4.0.0") == 0, made.reason()
    code, said = _delete(made, "nothing", DELETE)
    assert code == 0 and not said and not made.registered() and not made.home.exists(), said
    assert made.install("4.0.0") == 0, made.reason()
    with _hold(made, NOT_LOOKED_AT):
        code, said = _delete(made, "nothing", DELETE)
        assert code == 2 and re.search(NOTHING, said) and not re.search(f"{MISSING}|{KEYS}|{KEPT}|{GONE}", said), said
    code, said = _delete(made, "nothing", DELETE)  # most of the program is gone: nobody can be asked any more
    assert code == 3 and re.search(KEYS, said) and not made.registered(), said


@pytest.mark.parametrize("how", ["all", "old"])
def test_the_rest_of_a_deletion_that_was_moved_away_is_not_called_deleted(filled: Installation, how: str) -> None:
    assert _delete(filled, "part", DELETE)[0] == 2
    filled.home.rename(filled.home.with_name("renamed"))
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, how, DELETE)
        assert code == 2 and re.search(REST_AWAY, said) and re.search(KEYS, said) and not re.search(f"{GONE}|{SAFE}", said), said
        code, said = _delete(filled, how)
        assert code == 2 and re.search(REST_AWAY, said) and not re.search(GONE, said), "also the next one"
    code, said = _delete(filled, "all", DELETE)
    assert code == 3 and re.search(REST_AWAY, said) and not filled.registered(), said


@pytest.mark.parametrize("options", [(DELETE,), ()])
def test_what_stays_in_the_data_folder_is_named_and_is_no_plain_success(filled: Installation, options: tuple[str, ...]) -> None:
    """The second run finds a program that cannot answer any more, and says it all the same."""
    names = ("models", "我的 筆記", str(filled.home))
    (filled.home / "pados-home.json").touch()
    for name in ("models", "我的 筆記"):
        (filled.home / name).mkdir()
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, "rest", DELETE)
        assert code == 2 and re.search(GONE, said) and not re.search(f"{SAFE}|{KEPT}", said), said
        assert all(name in said for name in names), said
    (filled.home / "new since then").mkdir()
    code, said = _delete(filled, "rest", *options)
    assert code == 3 and not filled.registered() and re.search(f"{REST}", said) and "new since then" in said, said
    assert not re.search("did not make|不是由 PADOS 建立", said), "nobody can say that about files that came later"
    assert all(name in said for name in names) and "pados-home.json" not in said, said
    assert all((filled.home / name).is_dir() for name in ("models", "我的 筆記"))


def test_what_stays_is_named_also_when_nothing_else_is_in_the_way(filled: Installation) -> None:
    (filled.home / "models").mkdir()
    code, said = _delete(filled, "rest", DELETE)
    assert code == 3 and not filled.registered() and "models" in said and not re.search(f"{GONE}|{SAFE}|{KEPT}", said), said


def test_long_names_do_not_cut_the_end_of_the_message(filled: Installation) -> None:
    names = [f"{number:02} {'long ' * 30}".strip() for number in range(12)]
    for name in names:
        (filled.home / name).mkdir()
    code, said = _delete(filled, "rest", DELETE)
    assert code == 3 and re.search("delete the folder by hand|自行刪除該資料夾", said), said
    assert all(f"{name[:37]}..." in said for name in names[:10]) and said.rstrip().endswith("..."), said


def test_an_empty_data_folder_loses_its_keys_and_that_is_said(filled: Installation) -> None:
    shutil.rmtree(filled.home)
    filled.home.mkdir()
    code, said = _delete(filled, "empty", DELETE)
    assert code == 0 and re.search("is empty|是空的", said) and not re.search(f"{GONE}|{KEYS}|{MISSING}", said), said


def test_a_start_entry_that_cannot_be_read_stays_and_is_named(one: Installation) -> None:
    one.autostart.write_bytes(b"x")
    assert one.uninstall() == 0 and one.autostart.is_file() and one.autostart.name in one.reason(9)


def test_a_second_try_can_finish_the_deletion(filled: Installation) -> None:
    assert _delete(filled, "part", DELETE)[0] == 2
    code, said = _delete(filled, "all", DELETE)
    assert code == 0 and not said and not filled.home.exists() and not filled.program.exists()


def test_new_data_after_a_deletion_that_did_not_finish_is_not_called_deleted(filled: Installation) -> None:
    with _hold(filled, NOT_LOOKED_AT):
        assert _delete(filled, "all", DELETE)[0] == 2
    assert filled.install("4.0.0") == 0, filled.reason()
    with _hold(filled, NOT_LOOKED_AT):
        code, said = _delete(filled, "all")
        assert code == 2 and re.search(NOTHING, said) and not re.search(GONE, said), "the setup took the note away"
        _fill(filled)
        code, said = _delete(filled, "all", DELETE)
    assert code == 2 and re.search(KEPT, said) and re.search(SAFE, said) and NOT_LOOKED_AT in said, "both, although the answer is 2"
    assert _delete(filled, "all", DELETE)[0] == 3 and filled.home.exists()


def test_an_entry_of_the_start_menu_that_is_held_for_a_moment_goes_too(one: Installation) -> None:
    waiting = [_release_later(path, 2) for path in one.menu.iterdir()]
    assert waiting and one.uninstall() == 0, one.reason()
    for thread in waiting:
        thread.join()
    assert not one.menu.exists()


def test_an_uninstallation_that_left_a_part_says_so_and_can_be_repeated(one: Installation) -> None:
    """No program uses the file; the account may not delete it. The look before the first deletion cannot know that."""
    folder, everybody = one.program / "node", "*S-1-1-0"
    for path, right in ((folder, "DC"), (folder / "version.txt", "DE")):
        subprocess.run(["icacls", str(path), "/deny", f"{everybody}:({right})"], capture_output=True, check=True)
    try:
        with rights_count():
            assert one.uninstall() == 2 and re.search("[:：] ?node$", one.reason(5), re.MULTILINE) and one.registered(), one.reason(5)
        assert not (one.program / "cli").exists()
    finally:
        for path in (folder, folder / "version.txt"):
            subprocess.run(["icacls", str(path), "/remove:d", everybody], capture_output=True, check=True)
    assert (one.program / "uninstall.exe").is_file()
    assert one.uninstall() == 0 and not one.registered()


def test_a_lock_that_somebody_still_looks_at_is_no_other_setup(one: Installation) -> None:
    """The refusal that was seen once and could not be explained: after an uninstallation the lock can stay for a moment."""
    assert one.uninstall() == 0
    one.program.mkdir(exist_ok=True)
    (one.program / "setup.lock").touch()
    waiting = _release_later(one.program / "setup.lock", 1.5)
    assert one.install("2.0.0") == 0, one.reason()
    waiting.join()
    assert not (one.program / "setup.lock").exists()


@pytest.mark.parametrize("name", ["setup.switch", "setup.lock"])
def test_a_lock_that_is_no_file_is_named_and_is_no_other_setup(one: Installation, name: str) -> None:
    (one.program / name).mkdir()
    started = time.monotonic()
    assert one.install("2.0.0") == 2 and name in one.reason() and time.monotonic() - started < 60
    assert one.uninstall() == 2 and name in one.reason() and one.versions() == {"1.0.0"}
    (one.program / name).rmdir()
    for lock in ("setup.switch", "setup.lock"):  # left by a computer that was switched off
        (one.program / lock).touch()
        (one.program / lock).chmod(stat.S_IREAD)
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"}, one.reason()


def test_the_foreign_file_is_named(made: Installation) -> None:
    made.program.mkdir()
    (made.program / "letter.txt").touch()
    assert made.install("1.0.0") == 2 and "letter.txt" in made.reason()


@pytest.mark.parametrize("work", ["a command", "work on the data"])
def test_neither_setup_nor_uninstaller_interrupts_pados_at_work(one: Installation, work: str) -> None:
    """An update, a backup and a restore hold these locks. The program is damaged, so the setup itself has to look at them."""
    from pados.install import data_work, lifecycle_lock

    (one.home / "state").mkdir(parents=True)
    (one.home / lifecycle_lock.ID_FILE).write_text("0123456789abcdef" * 2, encoding="ascii")
    (one.program / "LICENSE").write_text("changed", encoding="ascii")
    with lifecycle_lock.lifecycle(one.home) if work == "a command" else data_work.changing(one.home):
        assert one.install("2.0.0") == 2 and "4" in one.reason() and one.versions() == {"1.0.0"}, one.reason()
        assert one.uninstall() == 2 and one.registered() and one.versions() == {"1.0.0"}, one.reason()
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"}, one.reason()


def test_data_beside_a_portable_program_is_never_taken_or_deleted(one: Installation) -> None:
    """``PADOS-Data`` belongs to the portable ZIP. The setup takes no folder with it, and an uninstaller leaves it where it is."""
    kept = one.program / "PADOS-Data" / "config" / "pados.env"
    kept.parent.mkdir(parents=True)
    kept.write_text("mine", encoding="ascii")
    code = one.install("2.0.0")
    assert (code == 0 or "PADOS-Data" in one.reason()) and kept.read_text(encoding="ascii") == "mine", one.reason()
    assert one.uninstall_as_windows_does(DELETE) in {0, 3} and not one.registered(), one.reason()
    assert kept.read_text(encoding="ascii") == "mine"
    assert one.install("2.0.0") == 2 and "PADOS-Data" in one.reason() and kept.read_text(encoding="ascii") == "mine"


@pytest.mark.parametrize("step", ["upgrade", "uninstall"])
def test_the_files_behind_a_junction_stay(one: Installation, tmp_path: Path, step: str) -> None:
    person = tmp_path / "person"
    person.mkdir()
    (person / "keep.txt").write_text("mine", encoding="ascii")
    for folder in ("package", "node"):
        subprocess.run([str(SYSTEM / "cmd.exe"), "/c", "mklink", "/J", str(one.program / folder / "link"), str(person)], check=True, capture_output=True)
    assert (one.install("2.0.0") if step == "upgrade" else one.uninstall()) == 0, one.reason()
    assert (person / "keep.txt").read_text(encoding="ascii") == "mine"
    assert not [name for name in FOLDERS if (one.program / name / "link").exists() or (one.program / f"{name}.old").exists()]


@pytest.mark.parametrize("step", ["repair", "uninstall"])
def test_a_damaged_program_that_runs_is_stopped(one: Installation, step: str) -> None:
    node = one.program / "node" / "node.exe"  # not in the list of files, so the program is damaged
    shutil.copyfile(SYSTEM / "PING.EXE", node)
    running = subprocess.Popen([str(node), "-n", "120", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        assert not _sound(one.program)
        assert (one.install("1.0.0") if step == "repair" else one.uninstall()) == 0, one.reason()
        assert running.poll() is not None
    finally:
        running.kill()
        running.wait()
    assert step == "uninstall" or _sound(one.program)


def _leftover(folder: Path) -> None:
    (folder / "package").mkdir(parents=True)
    (folder / "package" / "python.exe").write_bytes(b"MZ" + bytes(3 << 20))  # no program at all


def test_folders_of_earlier_setups_are_named_never_used_and_never_deleted(one: Installation) -> None:
    for name in ("old-0a1b2c3d", "new-0a1b2c3d", "package.old", "letters.old"):
        _leftover(one.program / name)
    for step, action in enumerate((lambda: one.install("2.0.0"), one.uninstall, lambda: one.install("1.0.0"))):
        before = len(one.reason(1000))
        assert action() == 0, one.reason(5)
        said, aside = one.reason(1000)[before:], [path for path in one.program.glob("old-*") if path.name != "old-0a1b2c3d"]
        assert len(aside) == 1 and (aside[0] / "package" / "package" / "python.exe").is_file(), "package.old was only moved"
        for folder in (one.program / "old-0a1b2c3d", one.program / "new-0a1b2c3d", *aside):
            assert f"{folder} (3 MB)" in said and any(folder.rglob("python.exe"))
        assert "letters.old" not in said
        if step == 1:  # the folder of the person is still there; a new installation would refuse because of it
            shutil.move(one.program / "letters.old", one.home.parent / "letters.old")
        else:
            assert _sound(one.program) and one.versions() == {("2.0.0", "", "1.0.0")[step]}
    assert (one.home.parent / "letters.old" / "package" / "python.exe").is_file()


def _setup_line(one: Installation, version: str) -> str:
    return f'"{one.setups[version]}" /S /APPID={one.app} /HOME={one.home} /D={one.program}'


def _when_it_moves(one: Installation, running: subprocess.Popen[bytes]) -> None:
    while running.poll() is None and not (one.program / "setup.pending").exists():
        time.sleep(0.0005)
    assert running.poll() is None


@pytest.mark.parametrize("held", ["package", "postgres"])
def test_when_only_the_setup_is_killed_its_child_a_start_and_a_second_setup_never_mix(one: Installation, held: str) -> None:
    file = (one.program / held / "version.txt").open("rb")  # the move waits here for some seconds
    running = subprocess.Popen(_setup_line(one, "2.0.0"), env=one.environment())
    try:
        _when_it_moves(one, running)
        moving = psutil.Process(running.pid).children(recursive=True)
        running.kill()  # and nothing else
        running.wait()
        assert [process for process in moving if process.is_running()], "the move goes on"
        starts = [subprocess.Popen([str(one.program / "PADOS.exe"), "check", "--quiet"], env=windows_program.CLEAN) for _ in range(2)]
        second = subprocess.Popen(_setup_line(one, "2.0.0"), env=one.environment())
        time.sleep(2)
    finally:
        file.close()
    codes, code = [start.wait(180) for start in starts], second.wait(180)
    assert set(codes) <= {0, 43} and code in {0, 2} and (code == 0 or one.reason()), (codes, code, one.reason())
    psutil.wait_procs(moving, 120)
    assert _sound(one.program) and one.versions() == ({"2.0.0"} if code == 0 else {"1.0.0"})
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"} and _sound(one.program)
    assert not (one.program / "setup.pending").exists() and not (one.program / "setup.switch").exists()


def test_a_pending_note_that_cannot_be_deleted_ends_the_setup_with_the_version_before(one: Installation) -> None:
    """Else the setup says that all is well, and the next start undoes it."""
    running = subprocess.Popen(_setup_line(one, "2.0.0"), env=one.environment())
    _when_it_moves(one, running)
    while True:
        try:
            handle = (one.program / "setup.pending").open("rb")  # Windows deletes no file that is open like this
            break
        except PermissionError:
            continue  # it is just being written
    try:
        assert running.wait(180) == 2 and "setup.pending" in one.reason()
    finally:
        handle.close()
    assert _sound(one.program) and one.versions() == {"1.0.0"}
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"}


def _with_guard(one: Installation, folder: Path, script: str) -> Path:
    """Setup 2.0.0 with another guard.ps1."""
    builder = windows_program.module("build_installer")
    here = folder / "installer"
    here.mkdir()
    for path in builder.HERE.glob("*.ns[ih]"):
        shutil.copyfile(path, here / path.name)
    (here / "guard.ps1").write_text(script, encoding="utf-8")
    stage = one.setups["2.0.0"].parent / "2.0.0" / "stage"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(builder, "HERE", here)
        builder.write_setup(stage, folder / "with-guard.exe", "2.0.0", folder / "work", fast=True)
    return folder / "with-guard.exe"


def test_when_windows_gives_no_answer_it_is_asked_again_and_a_refusal_says_why(made: Installation, tmp_path: Path) -> None:
    """After an uninstallation nothing is there that could answer for PADOS itself: the refusal that was seen once without a reason."""
    assert made.install("1.0.0") == 0 and made.uninstall() == 0
    (tmp_path / "work").mkdir()
    made.setups = {**made.setups, "none": _with_guard(made, tmp_path, "'made-up fault of WMI'; exit 20")}
    assert made.install("none") == 2
    said = made.reason(9)
    assert said.count("made-up fault of WMI") == 2 and "guard.ps1 answered 20" in said and "guard.ps1" not in made.reason()
    (tmp_path / "again" / "work").mkdir(parents=True)
    once = "$f = Join-Path $env:TEMP 'asked'; if (Test-Path $f) { exit 0 }; New-Item $f | Out-Null; 'made-up fault of WMI'; exit 20"
    made.setups = {**made.setups, "once": _with_guard(made, tmp_path / "again", once)}
    assert made.install("once") == 0, made.reason(9)


def test_a_process_that_cannot_be_read_does_not_end_the_guard(tmp_path: Path) -> None:
    script = (windows_program.INSTALLER / "guard.ps1").read_text(encoding="utf-8")
    strange = """
function Get-CimInstance { foreach ($path in 'C:\\bad|<name>', 'relative', $null, '\\\\?\\C:\\made-up\\a.exe', $env:TEST_LAST) {
    [pscustomobject]@{ ProcessId = 99999999; Name = 'node.exe'; ExecutablePath = $path; CommandLine = $null } } }
"""
    lock = tmp_path / "data" / "data" / "postgres" / "18"
    lock.mkdir(parents=True)
    (lock / "postmaster.pid").touch()  # a server that has just begun
    shell = SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    for last, expected in ((r"C:\elsewhere\node.exe", 0), (str(tmp_path / "program" / "node.exe"), 10)):
        done = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", strange + script], capture_output=True, timeout=120, check=False,
                              env={**os.environ, "PADOS_SETUP_DO": "running", "PADOS_SETUP_PROGRAM": str(tmp_path / "program"),
                                   "PADOS_SETUP_DATA": str(tmp_path / "data"), "TEST_LAST": last})
        assert done.returncode == expected, done.stdout


def test_an_unfinished_copy_with_a_junction_is_not_written_through(one: Installation, tmp_path: Path) -> None:
    builder = windows_program.module("build_installer")
    stage = one.setups["2.0.0"].parent / "2.0.0" / "stage"
    person, copy = tmp_path / "person", one.program / f"new-{builder.sha256_file(stage / 'pados-files.txt')[:8]}"
    for whole in (False, True):
        shutil.rmtree(person, ignore_errors=True)
        person.mkdir()
        (person / "version.txt").write_text("mine", encoding="ascii")
        place = copy if whole else copy / "node"
        place.parent.mkdir(exist_ok=True)
        subprocess.run([str(SYSTEM / "cmd.exe"), "/c", "mklink", "/J", str(place), str(person)], check=True, capture_output=True)
        assert one.install("2.0.0") == 0, one.reason()
        assert [path.name for path in person.iterdir()] == ["version.txt"] and (person / "version.txt").read_text(encoding="ascii") == "mine"
        assert _sound(one.program) and one.versions() == {"2.0.0"}


@pytest.mark.parametrize("text", ["", "version=1\r\nappid=x\r\nhome=C:\\Us"], ids=["empty", "cut"])
def test_a_record_that_was_cut_names_no_data_folder(one: Installation, text: str) -> None:
    record, starting = one.program / "install.txt", [str(one.program / "PADOS.exe"), "check", "--quiet"]
    assert record.read_text(encoding="utf-16").splitlines()[-1] == "complete=yes" and not (one.program / "install.txt.new").exists()
    record.write_text(text, encoding="utf-16")
    assert subprocess.run(starting, env=windows_program.CLEAN, check=False).returncode == 40 and one.uninstall() == 2
    line = f'"{one.setups["2.0.0"]}" /S /APPID={one.app} /D={one.program}'  # nobody names the data folder; the registry has it
    assert subprocess.run(line, timeout=300, check=False, env=one.environment()).returncode == 0, one.reason()
    assert f"home={one.home}" in record.read_text(encoding="utf-16").splitlines() and _sound(one.program)


def test_the_data_folder_of_another_installation_is_kept_or_the_setup_refuses(one: Installation) -> None:
    """The person chooses the folder of an installation that another entry of the list of programs belongs to."""
    other = f"{one.app}-2"
    line = f'"{one.setups["2.0.0"]}" /S /APPID={other} /D={one.program}'
    (one.program / "install.txt").write_text("version=1\r\n", encoding="utf-16")
    assert subprocess.run(line, timeout=300, check=False, env=one.environment()).returncode == 2 and "/HOME=" in one.reason()
    assert one.versions() == {"1.0.0"} and one.install("1.0.0") == 0


def test_the_setup_repairs_an_installation_whose_start_program_is_away(one: Installation) -> None:
    """A kill between two names on a disk without hard links."""
    (one.program / "PADOS.exe").rename(one.program / "PADOS.exe.old")
    (one.program / "setup.pending").write_text("pados-switch 1\nnew-0a1b2c3d\n+PADOS.exe\nend\n", encoding="ascii")
    assert one.install("2.0.0") == 0, one.reason()
    assert _sound(one.program) and one.versions() == {"2.0.0"} and not (one.program / "PADOS.exe.old").exists()
