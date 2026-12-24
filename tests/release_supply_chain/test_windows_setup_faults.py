# SPDX-License-Identifier: AGPL-3.0-only
"""The real setup program and uninstaller when something is in the way: a held file, what an earlier run left, a junction, and a damaged
PADOS that still runs."""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import psutil
import pytest

from tests.release_supply_chain import windows_program
from tests.release_supply_chain.test_windows_setup_runs import FOLDERS, SYSTEM, Installation, _sound, guard, made, pytestmark, setups

__all__ = ["guard", "made", "pytestmark", "setups"]  # fixtures of the other module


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
            process.kill()
        running.wait()
        assert windows_program.run(one.program / "PADOS.exe", "check", "--quiet").returncode == 0
        assert one.versions() in ({"1.0.0"}, {"2.0.0"}) and _sound(one.program)
        if one.versions() == {"2.0.0"}:
            assert one.install("1.0.0") == 0
    assert one.install("2.0.0") == 0 and one.versions() == {"2.0.0"}


@pytest.mark.parametrize("name", ["pados.ico", "node/version.txt", "install.txt"])
def test_a_file_that_is_held_for_a_moment_does_not_stay_after_an_uninstallation(one: Installation, name: str) -> None:
    waiting = _release_later(one.program / name, 2)
    assert one.uninstall() == 0, one.reason()
    waiting.join()
    assert not one.program.exists() or [path.name for path in one.program.iterdir()] == ["uninstall.exe"]
    assert one.install("2.0.0") == 0, one.reason()


def test_an_entry_of_the_start_menu_that_is_held_for_a_moment_goes_too(one: Installation) -> None:
    waiting = [_release_later(path, 2) for path in one.menu.iterdir()]
    assert waiting and one.uninstall() == 0, one.reason()
    for thread in waiting:
        thread.join()
    assert not one.menu.exists()


def test_an_uninstallation_that_left_a_part_says_so_and_can_be_repeated(one: Installation) -> None:
    with (one.program / "node" / "version.txt").open("rb"):
        assert one.uninstall() == 2 and re.search("[:：] ?node$", one.reason(3), re.MULTILINE) and one.registered()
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


def test_the_foreign_file_is_named(made: Installation) -> None:
    made.program.mkdir()
    (made.program / "letter.txt").touch()
    assert made.install("1.0.0") == 2 and "letter.txt" in made.reason()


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
