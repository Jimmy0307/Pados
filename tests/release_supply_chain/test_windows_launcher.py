# SPDX-License-Identifier: AGPL-3.0-only
"""The start programs PADOS.exe and pados-run.exe: they start nothing from a damaged folder, never lead to an error window of
Windows, and end what does not end by itself. ``guard`` watches the windows and the System log during every test."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterator
from ctypes import wintypes
from pathlib import Path

import psutil
import pytest

from tests.release_supply_chain import windows_program as made

pytestmark = pytest.mark.skipif(not made.can_build(), reason="needs Windows and the Visual C++ build tools")
Damage = Callable[[Path], None]


def _flip(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)


def _other_machine(path: Path) -> None:
    shutil.copyfile(made.WINDOWS / "SysWOW64" / "version.dll", path)


DAMAGES: dict[str, tuple[Damage, str]] = {
    "cut": (lambda path: path.write_bytes(path.read_bytes()[: min(1000, path.stat().st_size // 2)]), "FILE_WRONG_SIZE"),
    "empty": (lambda path: path.write_bytes(b""), "FILE_WRONG_SIZE"),
    "one byte": (_flip, "FILE_CHANGED"),
    "32-bit": (_other_machine, "FILE_NOT_64_BIT"),
    "missing": (lambda path: path.unlink(), "FILE_MISSING"),
}


@pytest.fixture(scope="module")
def stage(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("launcher")
    return made.make_stage(folder / "stage", made.compile_stand_in(folder / "stand-in"))


@pytest.fixture
def program(stage: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(stage, tmp_path / "程式 โปรแกรม with blanks"))


@pytest.fixture(autouse=True)
def guard(tmp_path: Path) -> Iterator[None]:
    with made.module("error_windows").ErrorWindowGuard(tmp_path.name + "\\"):
        yield


def test_a_sound_program_starts_and_gives_its_answer_and_exit_code(program: Path) -> None:
    done = made.run(program / "pados-run.exe", "stop", "--json", "a b", 'c"d')
    assert done.returncode == 7, done
    mode, *words = done.stdout.decode().splitlines()
    assert words == ["-I", "-B", "-m", "pados.install.desktop", "stop", "--json", "a b", 'c"d']
    assert int(mode.removeprefix("mode=")) & 0x8003 == 0x8003, "children show no window for a fault either"
    done = made.run(program / "pados-run.exe", "cli", "status", "--json", STAND_IN="3")
    _, script, *words = done.stdout.decode("mbcs").splitlines()
    assert done.returncode == 3 and script.endswith("\\cli\\bin\\pados.js") and words == ["status", "--json"]
    assert made.run(program / "PADOS.exe", "stop", "--quiet").returncode == 7


@pytest.mark.parametrize("damage", DAMAGES)
@pytest.mark.parametrize("name", [f"{made.PYTHON}/part.dll", f"{made.PYTHON}/python.exe", f"{made.PYTHON}/pythonw.exe", "node/node.exe",
                                  "postgres/version.txt"])
def test_nothing_starts_from_a_damaged_folder(program: Path, name: str, damage: str) -> None:
    change, code = DAMAGES[damage]
    if name.endswith(".txt"):
        code = {"FILE_CHANGED": "FILE_CHANGED", "FILE_MISSING": "FILE_MISSING"}.get(code, "FILE_WRONG_SIZE")
    change(program / name)
    for door in (("PADOS.exe", "start", "--quiet"), ("pados-run.exe", "stop", "--quiet"), ("pados-run.exe", "cli", "status")):
        done = made.run(program / door[0], *door[1:])
        assert done.returncode == 40 and b"mode=" not in done.stdout, door
    answer = json.loads(made.run(program / "pados-run.exe", "cli", "status", "--json").stdout)
    assert answer["ok"] is False and answer["code"] == code and answer["file"] == name.replace("/", "\\")
    assert answer["file"] in answer["cause"]
    log = (program / "pados-start.log").read_text(encoding="utf-8")
    assert log.count(code) == 4 and log.count(answer["file"]) == 4


@pytest.mark.parametrize("name", [f"{made.PYTHON}/version.dll", f"{made.PYTHON}/Lib/more/extra.PYD", "node/other.exe", "postgres/bin/x.dll",
                                  "version.dll", f"{made.PYTHON}/名稱.dll"])
def test_a_library_that_is_not_of_pados_starts_nothing(program: Path, name: str) -> None:
    """Windows would load a version.dll beside python.exe in place of its own."""
    (program / name).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(made.WINDOWS / "System32" / "version.dll", program / name)
    done = made.run(program / "pados-run.exe", "stop", "--json")
    answer = json.loads(done.stdout)
    assert (done.returncode, answer["code"], answer["file"]) == (40, "FILE_NOT_OF_PADOS", name.replace("/", "\\"))


def test_files_that_the_setup_makes_and_folders_that_nothing_uses_do_not_count(program: Path) -> None:
    for name in ("uninstall.exe", "pados-start.log", "install.txt", "package/notes.txt", "new-0a1b2c3d/x.dll", "package.old/x.dll"):
        (program / name).parent.mkdir(exist_ok=True)
        (program / name).write_bytes(b"x")
    (program / "install.txt").write_text("version=1\r\ncomplete=yes\r\n", encoding="utf-16")
    assert made.run(program / "pados-run.exe", "check").returncode == 0


def test_the_exit_codes_of_the_door_are_its_own() -> None:
    from pados.install import desktop

    source = (made.INSTALLER / "launcher" / "launcher.c").read_text(encoding="utf-8")
    door = {int(number) for number in re.findall(r" = (\d\d)[,\s]", source[source.index("enum {"):source.index("};")])}
    command_line = {int(number) for path in (made.ROOT / "packages" / "cli").glob("[bl]i[nb]/**/*.js")
                    for number in re.findall(r"exitCode(?: =|:) (\d+)|process\.exit\((\d+)\)", path.read_text(encoding="utf-8"))
                    for number in number if number}
    assert door == {40, 41, 42, 43, 44, 45, 46, 47, 48, 49} and command_line == {1, 2}
    assert not door & (command_line | set(desktop.EXIT_CODES.values()) | {0, 1, 2, 120})  # 1, 2 and 120: Python itself


def test_a_changed_list_is_no_list(program: Path) -> None:
    listed = program / "pados-files.txt"
    whole = listed.read_bytes()
    for content in (b"", whole[:-10], whole.replace(b"pythonw", b"pythonx"), whole.replace(b"\nend ", b"\n0 0 - x\nend ")):
        listed.write_bytes(content)
        assert made.run(program / "pados-run.exe", "check").returncode == 40
    listed.unlink()
    assert made.run(program / "pados-run.exe", "check").returncode == 40


def test_a_name_that_is_no_text_is_a_damaged_list(program: Path) -> None:
    """The list proves itself, and one of its names is not UTF-8. The answer names the list, and not what was in the memory before."""
    listed = program / "pados-files.txt"
    lines = listed.read_bytes().splitlines(keepends=True)[:-1]
    entry = next(number for number, line in enumerate(lines) if line.endswith(b" LICENSE\n") or line.endswith(b"version.txt\n"))
    text = b"".join([*lines[:entry], lines[entry][:-2] + b"\xff\xfe\n", *lines[entry + 1:]])
    listed.write_bytes(text + b"end " + hashlib.sha256(text).hexdigest().encode() + b"\n")
    for _ in range(5):
        done = made.run(program / "pados-run.exe", "stop", "--json")
        answer = json.loads(done.stdout)
        assert (done.returncode, answer["code"], answer["file"]) == (40, "FILE_LIST_DAMAGED", "pados-files.txt")


def test_what_the_check_could_not_know_ends_without_a_window(program: Path) -> None:
    """The library is damaged and the list says that it is right: Windows itself refuses the program (0xc000007b)."""
    library = program / made.PYTHON / "part.dll"
    library.write_bytes(library.read_bytes()[:1000])
    made.module("file_list").write(program, {"kernel32.dll"})
    done = made.run(program / "pados-run.exe", "stop", "--json")
    answer = json.loads(done.stdout)
    assert done.returncode == 41 and answer["code"] == "PROGRAM_NOT_STARTED" and answer["file"] == "0xC000007B"
    library.unlink()
    made.module("file_list").write(program, {"kernel32.dll"})
    assert json.loads(made.run(program / "pados-run.exe", "stop", "--json").stdout)["file"] == "0xC0000135"
    (program / made.PYTHON / "pythonw.exe").write_bytes(b"MZ truncated")
    made.module("file_list").write(program, {"kernel32.dll"})
    assert made.run(program / "PADOS.exe", "stop", "--quiet").returncode == 41


def test_a_crash_is_an_error_with_a_number(program: Path) -> None:
    done = made.run(program / "pados-run.exe", "stop", STAND_IN="crash")
    assert done.returncode == 41 and b"0xC0000005" in done.stderr


def test_a_missing_part_of_windows_is_named(program: Path) -> None:
    made.module("file_list").write(program, {"kernel32.dll", "not-in-windows.dll"})
    answer = json.loads(made.run(program / "pados-run.exe", "stop", "--json").stdout)
    assert (answer["code"], answer["file"]) == ("WINDOWS_PART_MISSING", "not-in-windows.dll")


def test_a_program_that_hangs_is_ended_with_everything_it_started_and_nothing_else(program: Path) -> None:
    other = subprocess.Popen([str(program / made.PYTHON / "python.exe")], env={**made.CLEAN, "STAND_IN": "hang"})
    try:
        done, limit = made.run_past_limit(program / "pados-run.exe", "stop", 1, STAND_IN="family")
        assert done.returncode == 42
        assert not psutil.pid_exists(int(done.stdout.split()[0])), "the grandchild is gone, too"
        assert other.poll() is None, "the same program, started by somebody else, still runs"
        assert f"PROGRAM_TIMED_OUT {limit}" in (program / "pados-start.log").read_text(encoding="utf-8")
    finally:
        other.kill()
        other.wait()


def _end_of_a_grandchild(program: Path, limit: int) -> tuple[bool, int]:
    """Was it gone when the start program came back, and with which exit code? A handle taken before its end knows both."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    running = subprocess.Popen([str(program / "pados-run.exe"), "--limit", str(limit), "stop"], stdout=subprocess.PIPE,
                               env={**made.CLEAN, "STAND_IN": "slow family"})
    assert running.stdout is not None
    said = running.stdout.readline()
    if not said and limit < 90:  # a slow machine: the limit was over before the grandchild was there
        running.wait(60)
        running.stdout.close()
        return _end_of_a_grandchild(program, 2 * limit)
    grandchild = wintypes.HANDLE(kernel32.OpenProcess(0x101000, False, int(said)))  # SYNCHRONIZE, LIMITED_INFORMATION
    assert running.wait(60) == 42
    gone = kernel32.WaitForSingleObject(grandchild, 0) == 0
    assert kernel32.WaitForSingleObject(grandchild, 30_000) == 0
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(grandchild, ctypes.byref(code))
    kernel32.CloseHandle(grandchild)
    running.stdout.close()
    return gone, code.value


def test_the_limit_ends_the_whole_job_before_it_is_reported(program: Path) -> None:
    """42 is the code with which the job ends its members: so the grandchild was in the job, and nothing else ended it. The start
    program once came back when only its own child was gone, while Windows still ended the others."""
    assert [_end_of_a_grandchild(program, 6) for _ in range(3)] == [(True, 42)] * 3


def _alive(program: Path) -> list[psutil.Process]:
    """Windows still lists a program for an instant after its end, so only one that runs counts. Nothing is waited for."""
    listed = [process for process in psutil.process_iter(["exe"]) if (process.info["exe"] or "").startswith(str(program))]
    return [process for process in listed if process.is_running()]


def _answered_before_the_limit(program: Path, seconds_more: int) -> subprocess.CompletedProcess[bytes]:
    """The child gives its answer before the limit and ends ``seconds_more`` after it. A slow machine gets a longer limit."""
    for limit in (3, 12, 48):
        done = made.run(program / "pados-run.exe", "--limit", str(limit), "start", "--json", seconds=limit + 60,
                        STAND_IN=f"answer {limit + seconds_more}")
        if b"RUNNING" in done.stdout:
            return done
    raise AssertionError(f"the stand-in did not answer in time: {done}")


def test_an_answer_that_was_given_at_the_limit_stays_the_only_one(program: Path) -> None:
    """Seen in an acceptance: PADOS ran and had said so, its program was just ending, and then "timed out" stood behind the answer."""
    done = _answered_before_the_limit(program, 2)
    assert (json.loads(done.stdout), done.returncode) == ({"status": "RUNNING"}, 7)
    assert not (program / "pados-start.log").exists()


def test_a_program_that_hangs_after_its_answer_is_ended_without_a_second_answer(program: Path) -> None:
    done = _answered_before_the_limit(program, 600)
    assert (json.loads(done.stdout), done.returncode) == ({"status": "RUNNING"}, 42)
    assert "PROGRAM_TIMED_OUT" in (program / "pados-start.log").read_text(encoding="utf-8")
    assert not _alive(program)


def test_a_child_that_goes_on_after_its_parent_is_left_alone(program: Path) -> None:
    """The server outlives the start program on purpose."""
    done = made.run(program / "pados-run.exe", "status", STAND_IN="0")
    assert done.returncode == 0


def test_nothing_starts_while_a_setup_works_on_the_folder(program: Path) -> None:
    lock = program / "setup.lock"
    held = os.open(lock, os.O_CREAT | os.O_RDWR)
    try:
        assert made.run(program / "pados-run.exe", "stop").returncode == 7, "a file that was left there means nothing"
    finally:
        os.close(held)
    with made.module("exclusive_file").held(lock):
        done = made.run(program / "pados-run.exe", "stop", "--json")
        assert done.returncode == 43 and json.loads(done.stdout)["code"] == "SETUP_IS_AT_WORK"


def test_a_path_that_is_too_long_is_refused_in_words(stage: Path, tmp_path: Path) -> None:
    longest = made.module("file_list").longest_folder(stage)
    for length, expected in ((longest, 0), (longest + 1, 44)):
        folder = tmp_path / ("x" * (length - len(str(tmp_path)) - 1))
        shutil.copytree(stage, f"\\\\?\\{folder}")
        assert made.run(folder / "pados-run.exe", "check").returncode == expected, length


def test_wrong_use_starts_nothing(program: Path) -> None:
    for words in (("nonsense",), ("--limit", "x", "stop"), ("--root",)):
        assert made.run(program / "pados-run.exe", *words).returncode == 45



def test_without_a_job_of_its_own_the_door_starts_nothing(program: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing could end all that the child starts, so it is ended before its first instruction. Windows no longer refuses a job inside a
    job; the refusal is compiled into a door made for this test."""
    builder = made.module("build_launcher")
    source = Path(shutil.copytree(builder.SOURCE, tmp_path / "source"))
    code, call = (source / "launcher.c").read_text(encoding="utf-8"), "AssignProcessToJobObject(job, child.hProcess)"
    assert code.count(call) == 1
    (source / "launcher.c").write_text(code.replace(call, "SetHandleInformation(NULL, 0, 0)"), encoding="utf-8")  # fails
    monkeypatch.setattr(builder, "SOURCE", source)
    door = builder.build(tmp_path / "door") / "pados-run.exe"
    done = made.run(door, "--root", str(program), "stop", "--json", STAND_IN="7")
    assert (done.returncode, json.loads(done.stdout)["code"]) == (41, "PROGRAM_NOT_STARTED"), done
    assert not _alive(program)
