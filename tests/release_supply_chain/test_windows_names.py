# SPDX-License-Identifier: AGPL-3.0-only
"""A folder whose name the code page of this Windows does not know. The private PostgreSQL can use it only by its short name, which not
every disk makes. The setup asks before it writes anything. A disk without short names is played by a changed copy of the start program."""
from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.release_supply_chain import test_windows_halt as halt
from tests.release_supply_chain import test_windows_setup_runs as runs
from tests.release_supply_chain import windows_program as made

pytestmark = [runs.pytestmark, pytest.mark.skipif(not made.can_build(), reason="needs Windows and the Visual C++ build tools")]
FOREIGN = "ไทย 한글"  # in no code page of Windows together


@pytest.fixture(scope="module")
def without_short_names(tmp_path_factory: pytest.TempPathFactory) -> Path:
    builder, work = made.module("build_launcher"), tmp_path_factory.mktemp("names")
    source = Path(shutil.copytree(builder.SOURCE, work / "source"))
    code, line = (source / "names.c").read_text(encoding="utf-8"), "    return length > 0 && length < MAX_PATH && in_code_page(name);\n"
    assert code.count(line) == 1
    (source / "names.c").write_text(code.replace(line, "    return length > MAX_PATH;\n"), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(builder, "SOURCE", source)
        return Path(builder.build(work / "door"))


@pytest.fixture
def installation(without_short_names: Path, tmp_path: Path) -> Iterator[runs.Installation]:
    installer, launcher = made.module("build_installer"), made.module("build_launcher")
    stand_in = made.compile_stand_in(tmp_path / "stand-in")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(launcher, "current", lambda: without_short_names)
        stage = made.make_stage(tmp_path / "stage", stand_in)
        installer.write_setup(stage, tmp_path / "1.0.0.exe", "1.0.0", tmp_path / "work", fast=True)
    one = runs.Installation({"1.0.0": tmp_path / "1.0.0.exe"}, tmp_path)
    yield one
    if (one.program / "uninstall.exe").is_file():
        one.uninstall()


def _names(door: Path, root: Path, home: Path) -> int:
    return made.run(door / "pados-run.exe", "--root", str(root), "names", f"{home}\\.").returncode


def test_a_folder_that_is_there_or_not_is_tried_out_and_nothing_stays(tmp_path: Path) -> None:
    door, there = made.module("build_launcher").current(), tmp_path / f"{FOREIGN} 1"
    there.mkdir()
    for root, home in ((tmp_path / "a", tmp_path / "b"), (there, there / "home"), (tmp_path / FOREIGN / FOREIGN / "x", tmp_path / f"{FOREIGN} 2")):
        assert _names(door, root, home) == 0, (root, home)
    assert list(tmp_path.iterdir()) == [there] and not list(there.iterdir())


def test_without_short_names_only_a_name_in_the_code_page_will_do(without_short_names: Path, tmp_path: Path) -> None:
    door, there = without_short_names, tmp_path / f"{FOREIGN} 1"
    there.mkdir()
    assert _names(door, tmp_path / "a", tmp_path / "b") == 0
    for root, home in ((there, tmp_path / "b"), (tmp_path / "a", there), (tmp_path / "a", tmp_path / FOREIGN / "x"), (there / "a", tmp_path / "b")):
        assert _names(door, root, home) == 49, (root, home)
    assert list(tmp_path.iterdir()) == [there] and not list(there.iterdir())


def test_the_setup_refuses_such_a_folder_before_it_writes_anything(installation: runs.Installation, tmp_path: Path) -> None:
    plain_home, folder = installation.home, tmp_path / FOREIGN
    assert installation.install("1.0.0", folder) == 2 and FOREIGN in installation.reason() and not folder.exists()
    installation.home = folder
    assert installation.install("1.0.0") == 2 and FOREIGN in installation.reason()
    assert not folder.exists() and not installation.program.exists() and not installation.registered() and not installation.menu.exists()
    installation.home = plain_home
    assert installation.install("1.0.0") == 0 and installation.registered(), installation.reason()


@pytest.fixture
def by_short_name(tmp_path: Path) -> Iterator[tuple[Path, subprocess.Popen[bytes]]]:
    """A program of PADOS that was started as PostgreSQL is in such a folder."""
    from pados.install.local_postgres import usable_path

    root = made.make_stage(tmp_path / FOREIGN, made.compile_stand_in(tmp_path / "stand-in"))
    (tmp_path / "home").mkdir()
    (root / "install.txt").write_text(f"version=1\r\nhome={tmp_path / 'home'}\r\ncomplete=yes\r\n", encoding="utf-16")
    short = usable_path(root / "node" / "node.exe")
    assert short.isascii()
    process = halt._hanging(Path(short))
    yield root, process
    process.kill()
    process.wait()


def test_the_setup_sees_a_program_that_runs_by_its_short_name(by_short_name: tuple[Path, subprocess.Popen[bytes]], tmp_path: Path) -> None:
    root, process = by_short_name
    done = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(made.INSTALLER / "guard.ps1")],
                          env={**os.environ, "PADOS_SETUP_DO": "running", "PADOS_SETUP_PROGRAM": str(root), "PADOS_SETUP_DATA": str(tmp_path / "home")},
                          capture_output=True, timeout=120, check=False)
    assert done.returncode == 10 and f"({process.pid})".encode() in done.stdout


@pytest.mark.parametrize("closed", [False, True])
def test_a_damaged_pados_ends_or_names_it(by_short_name: tuple[Path, subprocess.Popen[bytes]], closed: bool) -> None:
    root, process = by_short_name
    if closed:
        halt._close_to_others(process)
    (root / "LICENSE").write_text("changed", encoding="ascii")
    with halt._without_debug_privilege():
        done = made.run(root / "pados-run.exe", "stop")
    assert (done.returncode, process.poll() is None) == ((48, True) if closed else (40, False))
    assert not closed or f"({process.pid})".encode() in done.stderr
