# SPDX-License-Identifier: AGPL-3.0-only
"""Setups that start at the same moment. NSIS could give two of them the same temporary folder, and the first one to end deleted the
helpers of the other (docs/audits/P0_WINDOWS_RUNTIME_IMAGE_2026-12-24.md)."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.release_supply_chain import test_windows_setup_runs as runs
from tests.release_supply_chain import windows_program

pytestmark = runs.pytestmark
setups = runs.setups
guard = runs.guard
made = runs.made
Installation = runs.Installation
PAYLOAD = 70 << 20  # as the real setup: a small one of the build before never showed the error, one of this size did in each of 6 trials
ROUNDS = 5
HOLDER = "import sys, time; f = open(sys.argv[1], 'w'); print('open', flush=True); time.sleep(600)"


@pytest.fixture(scope="module")
def large(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """As large and as tightly packed as the real setup: it takes long enough to open for several of them to come to the same point."""
    builder, launchers = windows_program.module("build_installer"), windows_program.module("build_launcher")
    work = tmp_path_factory.mktemp("large")
    stage = work / "stage"
    for name in runs.FOLDERS:
        (stage / name).mkdir(parents=True)
        (stage / name / "version.txt").write_text("1.0.0", encoding="ascii")
    (stage / "cli" / "payload.bin").write_bytes(os.urandom(PAYLOAD))
    (stage / "LICENSE").write_text("x", encoding="ascii")
    builder.write_icon(stage / "pados.ico")
    for name in launchers.PROGRAMS:
        shutil.copyfile(launchers.current() / name, stage / name)
    windows_program.module("file_list").write(stage, {"kernel32.dll"})
    builder.write_setup(stage, work / "1.0.0.exe", "1.0.0", work / "work")
    return {"1.0.0": work / "1.0.0.exe"}


def _start(installation: runs.Installation, temporary: Path, version: str = "1.0.0") -> subprocess.Popen[bytes]:
    line = f'"{installation.setups[version]}" /S /APPID={installation.app} /HOME={installation.home} /D={installation.program}'
    return subprocess.Popen(line, env={**installation.environment(), "TEMP": str(temporary), "TMP": str(temporary)})


def _new(setups: dict[str, Path], root: Path) -> runs.Installation:
    root.mkdir()
    return Installation(setups, root)


def _nothing_was_written(installation: runs.Installation) -> bool:
    return not installation.program.exists() and not installation.registered()


@pytest.mark.parametrize("count", [2, 3])
def test_one_of_several_on_the_same_folder_installs(large: dict[str, Path], tmp_path: Path, count: int) -> None:
    for number in range(ROUNDS):
        one = _new(large, tmp_path / f"r{number}")
        try:
            codes = [process.wait(300) for process in [_start(one, one.log.parent) for _ in range(count)]]
            assert 0 in codes and set(codes) <= {0, 2}, (number, codes, one.reason(9))
            assert one.versions() == {"1.0.0"} and runs._sound(one.program) and "Windows 10" not in one.reason(9)
        finally:
            one.forget()


@pytest.mark.parametrize("count", [2, 3])
def test_all_of_several_on_different_folders_install(large: dict[str, Path], tmp_path: Path, count: int) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    for number in range(ROUNDS):
        several = [_new(large, tmp_path / f"r{number}{place}") for place in range(count)]
        try:
            codes = [process.wait(300) for process in [_start(one, shared) for one in several]]
            assert codes == [0] * count, (number, codes)
            assert all(one.versions() == {"1.0.0"} and runs._sound(one.program) for one in several)
        finally:
            for one in several:
                one.forget()
    assert [path.name for path in shared.iterdir() if path.name != "PADOS-setup.log"] == [], "no helper and no lock stays"


def test_the_turn_is_kept_until_the_folder_is_there() -> None:
    """Released earlier it helps only by chance, and a test with real setups would find that only by chance, too."""
    script = (runs.INSTALLER / "common.nsh").read_text(encoding="utf-8")
    body = script.split("Function ${UN}MakePluginsDir")[1].split("FunctionEnd")[0]
    places = [body.index(step) for step in ('FileOpen $R1 "$Damaged" w', "InitPluginsDir", "FileClose $R1", 'Delete "$Damaged"')]
    assert places == sorted(places) and "::" not in body[:places[1]], "no plug-in before, for that makes the folder"
    prepare = script.split("Function ${UN}Prepare")[1].split("FunctionEnd")[0]
    assert prepare.index("Call ${UN}MakePluginsDir") < prepare.index("File ") and "::" not in prepare
    for start in ("Function .onInit", "Function un.onInit"):
        first = (runs.INSTALLER / "pados.nsi").read_text(encoding="utf-8").split(start)[1].split("\n")[1].strip()
        assert first in {"Call Prepare", "Call un.Prepare"}, first


def _temporary(installation: runs.Installation) -> list[str]:
    return sorted(path.name for path in installation.log.parent.iterdir() if path.name != installation.log.name)


def test_a_refused_setup_and_an_uninstallation_leave_no_temporary_file(made: runs.Installation) -> None:
    made.program.mkdir()
    (made.program / "letter.txt").write_text("not PADOS", encoding="ascii")
    assert made.install("1.0.0") == 2 and _temporary(made) == []
    (made.program / "letter.txt").unlink()
    assert made.install("1.0.0") == 0 and _temporary(made) == []
    with (made.program / "node" / "version.txt").open("rb"):
        assert made.uninstall() == 2 and _temporary(made) == []
    assert made.uninstall() == 0 and _temporary(made) == []


def test_a_setup_that_was_killed_while_it_had_the_turn_blocks_nobody(made: runs.Installation) -> None:
    turn = made.log.parent / "PADOS-setup.turn"
    with subprocess.Popen([sys.executable, "-c", HOLDER, str(turn)], stdout=subprocess.PIPE) as holder:
        assert holder.stdout is not None and holder.stdout.readline().strip() == b"open"
        waiting = _start(made, made.log.parent)
        time.sleep(2)
        assert waiting.poll() is None and _nothing_was_written(made), "it waits for its turn"
        holder.kill()
    assert waiting.wait(300) == 0 and made.versions() == {"1.0.0"}


def test_a_turn_that_never_comes_is_said_in_words(made: runs.Installation) -> None:
    turn = made.log.parent / "PADOS-setup.turn"
    with windows_program.module("exclusive_file").held(turn):
        assert made.install("1.0.0") == 2 and str(turn) in made.reason() and _nothing_was_written(made)
    assert made.install("1.0.0") == 0


def _when(installation: runs.Installation, pattern: str, ready: Callable[[], bool], act: Callable[[Path], None], done: threading.Event) -> None:
    """Does something to the launcher of a running setup as soon as a file ``pattern`` is in its folder of helpers and ``ready``."""
    while not done.is_set():
        found = next(installation.log.parent.glob(f"ns*.tmp/{pattern}"), None)
        if found and ready():
            act(found.with_name("PADOS.exe"))
            return
        time.sleep(0.005)


@contextlib.contextmanager
def _meanwhile(installation: runs.Installation, pattern: str, ready: Callable[[], bool], act: Callable[[Path], None]) -> Iterator[None]:
    done = threading.Event()
    watcher = threading.Thread(target=_when, args=(installation, pattern, ready, act, done))
    watcher.start()
    try:
        yield
    finally:
        done.set()
        watcher.join()


def test_another_program_cannot_delete_the_launcher_of_a_setup(made: runs.Installation) -> None:
    """What the other setup did in the same folder. guard.ps1 comes after the launcher, so that is open by then."""
    tried: list[str] = []

    def delete(launcher: Path) -> None:
        try:
            launcher.unlink()
        except PermissionError:
            tried.append("refused")
        else:
            tried.append("deleted")

    with _meanwhile(made, "guard.ps1", lambda: True, delete):
        code = made.install("1.0.0")
    assert (tried, code) == (["refused"], 0), made.reason(9)
    assert not list(made.log.parent.glob("ns*.tmp")), "the setup itself could delete it at its end"


def _forbid(launcher: Path) -> None:
    """As a virus scanner or a rule of the company: Windows does not start this file."""
    subprocess.run([str(runs.SYSTEM / "icacls.exe"), str(launcher), "/deny", "*S-1-1-0:(X)"], check=True, capture_output=True)


def test_an_empty_folder_of_the_person_stays_when_the_setup_cannot_go_on(made: runs.Installation) -> None:
    made.program.mkdir()
    with _meanwhile(made, "guard.ps1", lambda: True, _forbid):  # after the check of the names: the next helper is the one that clears the way
        assert made.install("1.0.0") == 2
    assert made.program.is_dir() and not any(made.program.iterdir()) and not made.registered()


def test_an_uninstaller_whose_launcher_cannot_start_says_that(made: runs.Installation) -> None:
    assert made.install("1.0.0") == 0
    with _meanwhile(made, "PADOS.exe", lambda: True, _forbid):
        assert made.uninstall() == 2
    said = made.reason(9)
    assert "PADOS.exe" in said and re.search("part of the uninstaller|解除安裝程式的一部分", said), said
    assert not re.search("another program uses it|另一個程式正在使用", said), said
    assert made.registered() and made.versions() == {"1.0.0"}
    assert made.uninstall() == 0 and not made.registered()


@pytest.mark.parametrize("late", [False, True], ids=["at the beginning", "while the files are copied"])
def test_a_launcher_that_cannot_start_is_named(made: runs.Installation, late: bool) -> None:
    with _meanwhile(made, "PADOS.exe", (lambda: any(made.program.glob("new-*"))) if late else (lambda: True), _forbid):
        assert made.install("1.0.0") == 2
    said = made.reason(9)
    assert "PADOS.exe" in said and "()" not in said and "Windows 10" not in said, said
    assert late or _nothing_was_written(made), "stopped before the first file and the entry in the list of programs"
    assert made.install("1.0.0") == 0 and made.versions() == {"1.0.0"} and runs._sound(made.program)
