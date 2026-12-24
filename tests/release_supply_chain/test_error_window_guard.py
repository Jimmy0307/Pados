# SPDX-License-Identifier: AGPL-3.0-only
"""The guard of the installer tests finds a window and ends the program that shows it. The window is that of PADOS.exe for a person
who starts a damaged program; so this also shows that the message appears when nobody asked for silence."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.release_supply_chain import windows_program as made

pytestmark = pytest.mark.skipif(not made.can_build(), reason="needs Windows and the Visual C++ build tools")


def test_a_window_ends_the_program_and_fails_the_test(tmp_path: Path) -> None:
    program = made.make_stage(tmp_path / "stage", made.compile_stand_in(tmp_path / "stand-in"))
    damaged = program / made.PYTHON / made.HARMLESS
    damaged.write_bytes(b"x")
    made.module("file_list").write(program, {"kernel32.dll"})
    damaged.write_bytes(b"")
    guard = made.module("error_windows").ErrorWindowGuard(tmp_path.name + "\\")
    started = time.monotonic()
    with pytest.raises(made.module("error_windows").ErrorWindow, match=r"'PADOS' of PADOS\.exe"), guard:
        shown = subprocess.Popen([str(program / "PADOS.exe"), "open"], env=made.CLEAN)
        shown.wait(60)
        assert time.monotonic() - started < 30


def test_a_command_without_an_end_is_ended_with_what_it_started(tmp_path: Path) -> None:
    tools = made.module("error_windows")
    program = made.compile_stand_in(tmp_path / "stand-in") / "program.exe"
    with pytest.raises(tools.ErrorWindow, match="No end after 2 s.*program.exe"):
        tools.run_limited([str(program)], 2, cwd=tmp_path, env={**made.CLEAN, "STAND_IN": "family"}, output=tmp_path / "output")
    grandchild = int((tmp_path / "output.out").read_text().split()[0])
    assert not made.module("psutil").pid_exists(grandchild)


class _Program:
    def __init__(self, name: str, at: float, *, worked: bool) -> None:
        self.name, self.at, self._worked = name, at, worked

    def never_worked(self) -> bool:
        return not self._worked


def test_which_error_windows_belong_to_a_test() -> None:
    events = made.module("popup_events")

    def ours(caption: str, message: str, *started: _Program) -> bool:
        return bool(events.is_ours(events.Popup(100.0, caption, message), "run-0a1b\\", started))

    stuck, busy, early = (_Program("python.exe", 99.0, worked=False), _Program("python.exe", 99.0, worked=True),
                          _Program("python.exe", 80.0, worked=False))
    missing = "The code execution cannot proceed because python312.dll was not found."
    assert ours("python.exe - Bad Image", r"C:\temp\RUN-0A1B\python312.dll is not designed to run on Windows")
    assert not ours("python.exe - Bad Image", r"C:\temp\run-9999\python312.dll is not designed to run on Windows", stuck)
    assert ours("python.exe - System Error", missing, stuck) and ours("python.exe - 應用程式錯誤", "(0xc0000142)", busy, stuck)
    assert not ours("python.exe - System Error", missing) and not ours("python.exe - System Error", missing, busy, early)
    assert not ours("game.exe - System Error", missing, stuck) and not ours("node.exe - System Error", missing, stuck)


def test_a_window_of_windows_that_names_no_folder_is_found(tmp_path: Path) -> None:
    """A real one: the DLL of the program is not there, and the program is started without the error mode that prevents the window."""
    tools, stand_in = made.module("error_windows"), made.compile_stand_in(tmp_path / "stand-in", made.HARMLESS)
    program = tmp_path / "program" / "python.exe"  # without its DLL
    program.parent.mkdir()
    shutil.copyfile(stand_in / "program.exe", program)
    before, guard = {window for window, _, _ in tools.dialogs()}, tools.ErrorWindowGuard(tmp_path.name + "\\", dialogs_too=False)
    with pytest.raises(tools.ErrorWindow, match=rf"event 26.*python\.exe.*{re.escape(made.HARMLESS)}") as raised, guard:
        subprocess.Popen([str(program)], env=made.CLEAN, creationflags=0x04000000).wait(60)  # CREATE_DEFAULT_ERROR_MODE
    left = [title for window, _, title in tools.dialogs() if window not in before and made.HARMLESS in tools._words_in(window)]
    assert not left and "by hand" not in str(raised.value), "Windows leaves the window there when its program has ended"
    assert len(guard.stood) == 1 and guard.stood[0] < 5, guard.stood


_AT_THE_LIMIT = """
import argparse, sys, threading, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run
work = Path(sys.argv[2])
one = run.Run(work, work, argparse.Namespace(hosted=False, folder="", setup=None, zip=None, variants=None, evidence=work / "evidence.json"))
one.home = work / "home"
if sys.argv[3] == "no git":
    one.write_evidence = lambda result: 1 / 0
threading.Timer(1, one.end_at_the_limit, [80.0]).start()
one.step("a step that hangs", lambda: time.sleep(600))
"""


@pytest.mark.parametrize("evidence_fails", [False, True])
def test_a_run_at_its_limit_keeps_its_logs_and_ends(tmp_path: Path, evidence_fails: bool) -> None:
    (tmp_path / "home" / "logs").mkdir(parents=True)
    (tmp_path / "home" / "logs" / "pados-api.000001.log").write_text("the reason", encoding="utf-8")
    done = subprocess.run([sys.executable, "-c", _AT_THE_LIMIT, str(made.INSTALLER / "acceptance"), str(tmp_path),
                           "no git" if evidence_fails else ""], timeout=60, check=False)
    logs = tmp_path / "logs of the failure"
    assert done.returncode == 1 and (logs / "pados-api.000001.log").read_text(encoding="utf-8") == "the reason"
    assert (logs / "where it was.txt").stat().st_size > 100
    if not evidence_fails:
        evidence = json.loads((tmp_path / "evidence.json").read_text(encoding="utf-8"))
        assert evidence["result"] == "FAILED" and evidence["steps"][-1]["step"] == "a step that hangs"

def test_the_acceptance_names_what_changed_outside_of_it(tmp_path: Path) -> None:
    run, variants = made.module("run"), made.module("variants")
    folder = tmp_path / "PADOS"
    assert variants.entries("own_home", folder) == {"own_home": "ABSENT"}
    (folder / "data").mkdir(parents=True)
    before = variants.entries("own_home", folder)
    run.unchanged(before, variants.entries("own_home", folder))
    (folder / "cache").mkdir()
    with pytest.raises(run.AcceptanceFailed, match="changed, by this run or by another program: own_home/cache$"):
        run.unchanged(before, variants.entries("own_home", folder))
