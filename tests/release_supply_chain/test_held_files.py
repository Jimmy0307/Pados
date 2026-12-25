# SPDX-License-Identifier: AGPL-3.0-only
"""The acceptance run changes a file that somebody has open: it waits for a named program of others, and for nobody else."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from tests.release_supply_chain import windows_program as made

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the way Windows shares files")

# Open for reading, and nobody else may write: what a scanner does.
HOLD = ("import ctypes, sys, time; ctypes.windll.kernel32.CreateFileW(sys.argv[1], -2147483648, 1, None, 3, 0, None);"
        "print('open', flush=True); time.sleep(float(sys.argv[2]))")
Holder = Callable[..., int]
INSTALLATION = "PADOS-acceptance-0000"


@pytest.fixture
def hold() -> Iterator[Holder]:
    programs: list[subprocess.Popen[bytes]] = []

    def start(path: Path, seconds: float, program_file: str = sys._base_executable) -> int:  # type: ignore[attr-defined]
        # Not the start program of the virtual environment: it starts another python.exe, and that one would have the file open.
        program = subprocess.Popen([program_file, "-I", "-c", HOLD, str(path), str(seconds)], stdout=subprocess.PIPE)
        programs.append(program)
        assert program.stdout is not None and program.stdout.readline().strip() == b"open"
        return program.pid

    yield start
    for program in programs:
        program.kill()
        program.communicate()


def _run() -> SimpleNamespace:
    return SimpleNamespace(app_id=INSTALLATION, now="the step", held=[], guard=made.module("error_windows").ErrorWindowGuard(INSTALLATION))


@pytest.fixture
def own(tmp_path: Path) -> str:
    """A python.exe in the folder of the installation, with the library of the real one."""
    real, folder = Path(sys._base_executable).parent, tmp_path / INSTALLATION  # type: ignore[attr-defined]
    folder.mkdir()
    for file in (real / "python.exe", *real.glob("python3*.dll"), *real.glob("vcruntime*.dll")):
        shutil.copyfile(file, folder / file.name)
    (folder / f"python3{sys.version_info.minor}._pth").write_text(f"{real / 'Lib'}\n{real / 'DLLs'}\n", encoding="utf-8")
    return str(folder / "python.exe")


def _file(folder: Path) -> Path:
    path = folder / "ไทย node.exe"
    path.write_bytes(b"whole")
    return path


def test_it_waits_for_a_program_of_others_and_writes_down_who_it_was(tmp_path: Path, hold: Holder) -> None:
    run, path = _run(), _file(tmp_path)
    holder = hold(path, 1.5)
    made.module("held_files").change(run, path, lambda file: file.write_bytes(b"cut"))
    assert path.read_bytes() == b"cut"
    (note,) = run.held
    assert (note["result"], note["file"], note["step"]) == ("WAITED", path.name, "the step") and 0.5 < note["seconds"] < 30
    assert [(one["pid"], Path(one["path"]).name) for one in note["holders"]] == [(holder, "python.exe")]


def test_a_program_of_the_installation_is_a_failure_at_once(tmp_path: Path, hold: Holder, own: str) -> None:
    run, path = _run(), _file(tmp_path)
    hold(path, 30, own)
    held, began = made.module("held_files"), time.monotonic()
    with pytest.raises(held.FileHeld, match="python.exe"):
        held.change(run, path, lambda file: file.write_bytes(b"cut"))
    assert time.monotonic() - began < 10 and run.held[0]["result"] == "FAILED" and path.read_bytes() == b"whole"


def test_a_program_of_others_that_does_not_let_go_is_a_failure(tmp_path: Path, hold: Holder) -> None:
    run, path = _run(), _file(tmp_path)
    hold(path, 30)
    held = made.module("held_files")
    with pytest.raises(held.FileHeld, match="python.exe"):
        held.change(run, path, Path.unlink, seconds=1)
    assert path.exists() and run.held[0]["result"] == "FAILED"


def _refused_once() -> Callable[[Path], None]:
    """The holder is gone when somebody asks for its name."""
    refusals = iter([PermissionError(13, "Permission denied")])

    def action(path: Path) -> None:
        for refusal in refusals:
            raise refusal
        path.write_bytes(b"cut")

    return action


def test_without_a_name_it_goes_on_only_when_nothing_of_the_installation_ran(tmp_path: Path) -> None:
    run, path = _run(), _file(tmp_path)
    made.module("held_files").change(run, path, _refused_once())
    (note,) = run.held
    assert path.read_bytes() == b"cut" and note["result"] == "WAITED" and note["holders"] == [] and note["at"]
    assert "holder not named, no program of the installation was running" in note["not_named"]


def test_without_a_name_and_a_program_that_the_guard_saw_just_before_is_a_failure(tmp_path: Path, hold: Holder, own: str) -> None:
    run, path, other = _run(), _file(tmp_path), tmp_path / "other"
    other.write_bytes(b"")
    seen = hold(other, 30, own)
    assert seen in run.guard.own()
    psutil.Process(seen).kill()
    psutil.wait_procs([psutil.Process(seen)] if psutil.pid_exists(seen) else [], timeout=5)
    held = made.module("held_files")
    with pytest.raises(held.FileHeld, match="programs of the installation were running"):
        held.change(run, path, _refused_once())
    assert path.read_bytes() == b"whole" and run.held[0]["result"] == "FAILED"


def _start_program(run: SimpleNamespace, folder: Path, program: str, code: str, *arguments: str) -> bytes:
    """As the acceptance run starts a program of the installation: it waits for the end and tells the guard."""
    command = [program, "-I", "-c", code, *arguments]
    done = made.module("error_windows").run_limited(command, 60, cwd=folder, env=dict(os.environ), output=folder / "output", ended=run.guard.note_end)
    assert done[0] == 0, done
    return bytes(done[1])


def test_a_start_program_whose_end_was_awaited_holds_nothing(tmp_path: Path, own: str) -> None:
    """It ended some milliseconds before, and the guard had seen it while it ran."""
    run, path = _run(), _file(tmp_path)
    looked = threading.Timer(0.3, run.guard.own)
    looked.start()
    _start_program(run, tmp_path, own, "import time; time.sleep(1.2)")
    looked.join()
    assert run.guard._own_last
    made.module("held_files").change(run, path, _refused_once())
    (note,) = run.held
    assert note["result"] == "WAITED" and path.read_bytes() == b"cut"
    assert len(note["awaited_before"]) == 1 and "python.exe" in note["awaited_before"][0]


def test_what_an_awaited_program_started_and_left_behind_is_a_failure(tmp_path: Path, own: str) -> None:
    """Its child has the file open and ends 0.1 seconds after the refusal."""
    run, path, go = _run(), _file(tmp_path), tmp_path / "go"
    child = HOLD.replace("time.sleep(float(sys.argv[2]))", "exec('import os\\nwhile not os.path.exists(sys.argv[2]): pass'); time.sleep(0.1)")
    code = ("import subprocess, sys; child = subprocess.Popen([sys.executable, '-I', '-c', *sys.argv[1:]], stdout=subprocess.PIPE);"
            "child.stdout.readline(); print(child.pid)")
    left = int(_start_program(run, tmp_path, own, code, child, str(path), str(go)))
    assert left not in run.guard.awaited and len(run.guard.awaited) == 1

    def action(file: Path) -> None:
        go.touch()
        file.write_bytes(b"cut")

    held = made.module("held_files")
    with pytest.raises(held.FileHeld):
        held.change(run, path, action)
    assert path.read_bytes() == b"whole" and run.held[0]["result"] == "FAILED"
    psutil.wait_procs([psutil.Process(left)] if psutil.pid_exists(left) else [], timeout=10)


def test_a_program_of_the_installation_that_ends_within_a_tenth_of_a_second_is_a_failure(tmp_path: Path, own: str) -> None:
    """The guard has not seen it, and nobody can name it any more when Windows has looked through all open files."""
    run, path = _run(), _file(tmp_path)
    code = HOLD.replace("time.sleep(float(sys.argv[2]))", "sys.stdin.readline(); time.sleep(0.05)")
    program = subprocess.Popen([own, "-I", "-c", code, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert program.stdin is not None and program.stdout is not None and program.stdout.readline().strip() == b"open"
    asked: list[float] = []

    def action(file: Path) -> None:
        if not asked and program.stdin is not None:
            asked.append(time.monotonic())
            program.stdin.write(b"\n")
            program.stdin.flush()
        file.write_bytes(b"cut")

    held = made.module("held_files")
    with pytest.raises(held.FileHeld):
        held.change(run, path, action)
    program.communicate()
    assert path.read_bytes() == b"whole" and run.held[0]["result"] == "FAILED"


def test_the_fourth_refusal_in_one_step_is_a_failure(tmp_path: Path) -> None:
    run, path = _run(), _file(tmp_path)
    held = made.module("held_files")
    for _ in range(3):
        held.change(run, path, _refused_once())
    with pytest.raises(held.FileHeld, match="more than 3 refusals"):
        held.change(run, path, _refused_once())
    run.now = "the next step"
    held.change(run, path, _refused_once())
    assert [note["result"] for note in run.held] == ["WAITED", "WAITED", "WAITED", "FAILED", "WAITED"]


def test_which_programs_are_ours() -> None:
    is_ours = made.module("held_files").is_ours
    service = {"pid": 1, "name": "svchost.exe", "path": r"C:\Windows\System32\svchost.exe", "services": ["DiagTrack"]}
    assert not is_ours(service, "PADOS-acceptance-0000")
    for ours in ({**service, "name": "conhost.exe"}, {**service, "name": "PADOS.exe"},
                 {**service, "name": "node.exe", "path": r"C:\x\PADOS-acceptance-0000\node\node.exe"}):
        assert is_ours(ours, "PADOS-acceptance-0000"), ours


@pytest.mark.parametrize(("path", "shown"), [
    (str(made.WINDOWS / "System32" / "svchost.exe"), str(made.WINDOWS / "System32" / "svchost.exe")),
    (r"D:\people\somebody\AppData\Local\Private Program\reader.exe", "reader.exe"),
    (str(made.WINDOWS) + r"Other\reader.exe", "reader.exe"),
    (r"D:\people\somebody\work\PADOS-acceptance-0000 x\Program Files\node\node.exe", r"PADOS-acceptance-0000 x\Program Files\node\node.exe")])
def test_the_evidence_names_no_folder_of_a_person(path: str, shown: str) -> None:
    holder = {"pid": 1, "name": Path(path).name, "path": path}
    assert made.module("held_files").shown(holder, INSTALLATION) == {**holder, "path": shown} and holder["path"] == path


def test_what_ended_meanwhile_is_ours_unless_its_parent_is_of_another_installation(monkeypatch: pytest.MonkeyPatch) -> None:
    held, run = made.module("held_files"), _run()
    other = (10, 1, "postgres.exe", r"C:\x\PADOS-acceptance-1111\postgres\bin\postgres.exe")
    monkeypatch.setattr(held, "right_now", lambda: [other, (11, 10, "postgres.exe", None)])
    assert held._own_right_now(run) == []
    monkeypatch.setattr(held, "right_now", lambda: [other, (12, 9, "postgres.exe", None), (13, os.getpid(), "node.exe", None), (14, 9, "notepad.exe", None)])
    assert held._own_right_now(run) == ["postgres.exe (12)", "node.exe (13)"]


def test_the_scene_of_a_failure_names_who_has_which_file_open(tmp_path: Path, hold: Holder, own: str) -> None:
    path = _file(tmp_path)
    holder = hold(path, 30, own)
    scene = made.module("held_files").scene(INSTALLATION, [path, tmp_path / "gone.dll"])
    assert [one["pid"] for one in scene["open_files"][path.name]] == [holder] and scene["missing_files"] == ["gone.dll"]
    assert holder in [one["pid"] for one in scene["programs_of_the_installation"]] and tmp_path.name not in str(scene)
