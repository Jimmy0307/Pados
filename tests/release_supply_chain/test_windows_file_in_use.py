# SPDX-License-Identifier: AGPL-3.0-only
"""A program of Windows or a virus scanner reads a file of PADOS that was written a moment ago. It lets others read, delete and rename the
file, but not write it. That is no damage: the check waits, and then it says that the file is in use."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.release_supply_chain import windows_program
from tests.release_supply_chain.test_windows_setup_runs import Installation, _sound, answering, guard, made, pytestmark, setups

__all__ = ["answering", "guard", "made", "pytestmark", "setups"]  # fixtures of the other module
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


@pytest.mark.parametrize(("share", "words"), [(LIKE_A_READER_OF_WINDOWS, ["check", "--flush"]), (0, ["start"]), (0, ["stop"])])
def test_a_file_that_stays_in_use_is_not_called_damaged(program: Path, share: int, words: list[str]) -> None:
    began = time.monotonic()
    with _held(program / "node" / "version.txt", share):
        done = _check(program, *words)
    answer = json.loads(done.stdout)
    assert (done.returncode, answer["code"], answer["file"]) == (40, "FILE_IN_USE", "node\\version.txt")
    assert time.monotonic() - began >= (WAITED_BY_SETUP if "--flush" in words else WAITED) and b"mode=" not in done.stdout
    assert not re.search("damaged|損壞|setup program|安裝程式", answer["cause"]), answer["cause"]
    assert windows_program.run(program / "pados-run.exe", "check").returncode == 0


def test_a_file_that_nobody_may_read_is_still_unreadable_at_once(program: Path) -> None:
    (program / "node" / "version.txt").unlink()
    (program / "node" / "version.txt").mkdir()  # refused with "access denied", and no waiting helps
    began = time.monotonic()
    done = windows_program.run(program / "pados-run.exe", "check", "--json")
    assert json.loads(done.stdout)["code"] == "FILE_UNREADABLE" and time.monotonic() - began < WAITED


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
