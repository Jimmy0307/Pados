# SPDX-License-Identifier: AGPL-3.0-only
"""The guard of the installer tests finds a window and ends the program that shows it. The window is that of PADOS.exe for a person
who starts a damaged program; so this also shows that the message appears when nobody asked for silence."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from tests.release_supply_chain import windows_program as made

pytestmark = pytest.mark.skipif(not made.can_build(), reason="needs Windows and the Visual C++ build tools")


def test_a_window_ends_the_program_and_fails_the_test(tmp_path: Path) -> None:
    program = made.make_stage(tmp_path / "stage", made.compile_stand_in(tmp_path / "stand-in"))
    (program / made.PYTHON / "part.dll").write_bytes(b"")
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
