# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS can be stopped when a file of it is damaged: by the start programs themselves, without its Python, Node or pg_ctl, and only
what belongs to this installation. The database is a real one when this checkout has the private PostgreSQL."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import psutil
import pytest

from tests.release_supply_chain import windows_program as made

pytestmark = pytest.mark.skipif(not made.can_build(), reason="needs Windows and the Visual C++ build tools")
POSTGRES = made.INSTALLER / "build" / "postgres"


@pytest.fixture(scope="module")
def stage(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("halt")
    return made.make_stage(folder / "stage", made.compile_stand_in(folder / "stand-in"))


@pytest.fixture
def program(stage: Path, tmp_path: Path) -> Path:
    root = Path(shutil.copytree(stage, tmp_path / "程式 โปรแกรม"))
    (tmp_path / "資料 home" / "state").mkdir(parents=True)
    (root / "install.txt").write_text(f"version=1\r\nhome={tmp_path / '資料 home'}\r\ncomplete=yes\r\n", encoding="utf-16")
    return root


@pytest.fixture(autouse=True)
def guard(tmp_path: Path) -> Iterator[None]:
    with made.module("error_windows").ErrorWindowGuard(tmp_path.name + "\\"):
        yield


def _hanging(path: Path) -> subprocess.Popen[bytes]:
    return subprocess.Popen([str(path)], env={**made.CLEAN, "STAND_IN": "hang"}, stdout=subprocess.DEVNULL)


def _server(program: Path, home: Path) -> Path:
    """The copy of the runtime in the data folder, from which the server runs."""
    folder = home / "runtime" / "1.0.0" / "python"
    shutil.copytree(program / made.PYTHON, folder)
    return folder / "python.exe"


def test_what_belongs_to_a_damaged_installation_is_ended_and_nothing_else(program: Path, tmp_path: Path) -> None:
    server, foreign = _server(program, tmp_path / "資料 home"), tmp_path / "another" / "python.exe"
    shutil.copytree(program / made.PYTHON, foreign.parent)
    ours = [_hanging(program / made.PYTHON / "pythonw.exe"), _hanging(program / "node" / "node.exe"), _hanging(server)]
    other = _hanging(foreign)
    try:
        (program / "cli" / "version.txt").write_text("changed", encoding="ascii")
        done = made.run(program / "pados-run.exe", "stop", "--json")
        answer = json.loads(done.stdout)
        assert (done.returncode, answer["code"], answer["file"]) == (40, "FILE_WRONG_SIZE", "cli\\version.txt")
        assert [process.poll() is not None for process in ours] == [True] * 3 and other.poll() is None
    finally:
        for process in (*ours, other):
            process.kill()
            process.wait()


@pytest.mark.parametrize("words", [("PADOS.exe", "stop", "--quiet"), ("pados-run.exe", "cli", "down"),
                                   ("pados-run.exe", "cli", "--json", "down"), ("PADOS.exe", "delete-data", "--yes", "--quiet")])
def test_each_way_to_stop_works_and_no_other_command_stops(program: Path, words: tuple[str, ...]) -> None:
    running = _hanging(program / "node" / "node.exe")
    try:
        (program / "LICENSE").write_text("changed", encoding="ascii")
        for other in (("cli", "status"), ("status",), ("start", "--quiet"), ("cli", "backup", "down"), ("cli", "--json", "backup", "down")):
            assert made.run(program / "pados-run.exe", *other).returncode == 40 and running.poll() is None, other
        assert made.run(program / words[0], *words[1:]).returncode == 40 and running.poll() is not None
    finally:
        running.kill()
        running.wait()


def test_the_server_is_asked_before_it_is_ended(program: Path, tmp_path: Path) -> None:
    home = tmp_path / "資料 home"
    server = _hanging(_server(program, home))
    seen, state = [], {"pid": server.pid, "instance_id": "11111111-2222-3333-4444-555555555555"}
    (home / "state" / "services.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    (program / "LICENSE").write_text("changed", encoding="ascii")
    stopping = subprocess.Popen([str(program / "pados-run.exe"), "stop"], env=made.CLEAN, stderr=subprocess.DEVNULL)
    try:
        while stopping.poll() is None and not seen:
            time.sleep(0.02)
            if (home / "state" / "api.stop").is_file():
                time.sleep(0.2)
                seen.append((home / "state" / "api.stop").read_text(encoding="ascii"))
                server.kill()  # as the real server ends by itself
        assert stopping.wait(60) == 40 and seen == [state["instance_id"]] and not (home / "state" / "api.stop").exists()
    finally:
        server.kill()
        server.wait()


def _overwrite(path: Path, content: bytes) -> None:
    """Windows, or a virus scanner, can hold a program for a moment after it ended."""
    deadline = time.monotonic() + 20
    while True:
        try:
            path.write_bytes(content)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


@pytest.mark.skipif(not (POSTGRES / "bin" / "pg_ctl.exe").is_file(), reason="packages/installer/build_postgres.py makes it")
def test_a_real_database_is_shut_down_in_order(program: Path, tmp_path: Path) -> None:
    program = program.rename(tmp_path / "plain")  # initdb itself needs that; pados.install.local_postgres knows a way around it
    shutil.copytree(POSTGRES, program / "postgres", dirs_exist_ok=True)
    made.module("file_list").write(program, {"kernel32.dll"})
    data, tools = tmp_path / "data", program / "postgres" / "bin"
    quiet = {"check": True, "stdout": subprocess.DEVNULL, "env": {**made.CLEAN, "LC_ALL": "C"}, "timeout": 120}
    subprocess.run([str(tools / "initdb.exe"), "-D", str(data), "-U", "pados", "-A", "trust", "--no-sync", "-E", "UTF8", "--locale=C"], **quiet)
    port = made.module("socket").socket()
    port.bind(("127.0.0.1", 0))
    number = port.getsockname()[1]
    port.close()
    log = tmp_path / "server.log"
    subprocess.run([str(tools / "pg_ctl.exe"), "start", "-D", str(data), "-w", "-l", str(log), "-o", f"-p {number} -c listen_addresses=127.0.0.1"], **quiet)
    pid = int((data / "postmaster.pid").read_text(encoding="ascii").splitlines()[0])
    try:
        _overwrite(tools / "pg_ctl.exe", b"MZ")  # the program that usually stops it
        assert made.run(program / "pados-run.exe", "stop", seconds=120).returncode == 40
        assert not psutil.pid_exists(pid) and not (data / "postmaster.pid").exists()
        assert "database system is shut down" in log.read_text(encoding="utf-8", errors="replace")
    finally:
        with contextlib.suppress(psutil.NoSuchProcess):
            psutil.Process(pid).kill()


def test_at_the_limit_a_server_that_is_up_stays(program: Path) -> None:
    """The program that shows a page or a question can wait for days; only that program is ended then."""
    done, _ = made.run_past_limit(program / "pados-run.exe", "start", 2, STAND_IN="server")
    server = int(done.stdout.split()[0])
    try:
        assert done.returncode == 42 and psutil.pid_exists(server)
        assert len([1 for process in psutil.process_iter(["exe"]) if (process.info["exe"] or "").startswith(str(program))]) == 1
    finally:
        psutil.Process(server).kill()


def test_a_check_that_gets_no_answer_from_the_disk_ends(program: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    builder = made.module("build_launcher")
    source = Path(shutil.copytree(builder.SOURCE, tmp_path / "source"))
    code = (source / "check.c").read_text(encoding="utf-8")
    place = "    Work *work = argument;\n"
    assert code.count("CHECK_SECONDS 600u") == 1 and code.count(place) == 1
    (source / "check.c").write_text(code.replace("CHECK_SECONDS 600u", "CHECK_SECONDS 1u").replace(place, f"{place}    Sleep(INFINITE);\n"), encoding="utf-8")
    monkeypatch.setattr(builder, "SOURCE", source)
    door = builder.build(tmp_path / "door") / "pados-run.exe"
    started = time.monotonic()
    done = made.run(door, "--root", str(program), "status", "--json")
    assert (done.returncode, json.loads(done.stdout)["code"]) == (40, "FILE_UNREADABLE") and time.monotonic() - started < 20


@pytest.mark.parametrize("name", [f"{made.PYTHON}/Lib/site-packages/x.pth", f"{made.PYTHON}/Lib/sitecustomize.py", "cli/lib/more.js"])
def test_a_script_that_is_not_of_pados_starts_nothing(program: Path, name: str) -> None:
    (program / name).parent.mkdir(parents=True, exist_ok=True)
    (program / name).write_text("", encoding="ascii")
    assert json.loads(made.run(program / "pados-run.exe", "status", "--json").stdout)["code"] == "FILE_NOT_OF_PADOS"
    assert os.path.exists(program / name)


def _takes(home: Path) -> str:
    """The id of the lock that packages/cli/lib/lifecycle-lock.js takes for every command that starts, stops, updates or restores."""
    (home / "state" / "lifecycle.id").write_text("0123456789abcdef" * 2, encoding="ascii")
    return "0123456789abcdef" * 2


def test_an_update_or_backup_at_work_is_not_ended(program: Path, tmp_path: Path) -> None:
    from pados.install.lifecycle_lock import _take

    home = tmp_path / "資料 home"
    release, running = _take(_takes(home)), _hanging(program / "node" / "node.exe")
    assert release is not None
    try:
        (program / "LICENSE").write_text("changed", encoding="ascii")
        lines = [["PADOS.exe", "stop", "--quiet"], ["pados-run.exe", "stop", "--json"], ["pados-run.exe", "cli", "down"]]
        stopping = [subprocess.Popen([str(program / name), *words], env=made.CLEAN, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    for name, *words in lines]
        said = [process.communicate(timeout=90)[0] for process in stopping]
        assert [process.returncode for process in stopping] == [4, 4, 1] and running.poll() is None
        assert json.loads(said[1])["code"] == "PADOS_BUSY"
        release()
        assert made.run(program / "pados-run.exe", "stop").returncode == 40 and running.poll() is not None
    finally:
        running.kill()
        running.wait()


def test_a_backup_that_the_pages_started_is_not_ended(program: Path, tmp_path: Path) -> None:
    """It holds only the lock of the data; the lock of the commands is free."""
    from pados.install import data_work

    home = tmp_path / "資料 home"
    _takes(home)
    running = _hanging(program / "node" / "node.exe")
    try:
        (program / "LICENSE").write_text("changed", encoding="ascii")
        with data_work.changing(home):
            done = made.run(program / "pados-run.exe", "stop", "--json", seconds=90)
            assert (done.returncode, json.loads(done.stdout)["code"]) == (4, "PADOS_BUSY") and running.poll() is None
        assert made.run(program / "pados-run.exe", "stop").returncode == 40 and running.poll() is not None
        with data_work.changing(home, wait=0.0):  # and it was given back
            pass
    finally:
        running.kill()
        running.wait()


def test_no_command_begins_while_a_damaged_program_is_stopped(program: Path, tmp_path: Path) -> None:
    from pados.install.lifecycle_lock import _take

    home = tmp_path / "資料 home"
    name, server = _takes(home), _hanging(_server(program, home))
    (home / "state" / "services.json").write_text(json.dumps({"pid": server.pid, "instance_id": "x"}), encoding="utf-8")
    (program / "LICENSE").write_text("changed", encoding="ascii")
    stopping = subprocess.Popen([str(program / "pados-run.exe"), "stop"], env=made.CLEAN, stderr=subprocess.DEVNULL)
    try:
        while not (home / "state" / "api.stop").exists() and stopping.poll() is None:
            time.sleep(0.02)
        assert stopping.poll() is None and _take(name) is None
        server.kill()
        assert stopping.wait(60) == 40
        release = _take(name)
        assert release is not None
        release()
    finally:
        server.kill()
        server.wait()


def _close_to_others(process: subprocess.Popen[bytes]) -> None:
    """As a program with administrator rights is for this account: it cannot be opened."""
    import ctypes

    security = ctypes.c_void_p()
    api, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetKernelObjectSecurity = api.SetKernelObjectSecurity
    assert api.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(D;;0x1fffff;;;WD)", 1, ctypes.byref(security), None)
    assert api.SetKernelObjectSecurity(ctypes.c_void_p(int(process._handle)), 4, security)  # type: ignore[attr-defined]


@contextlib.contextmanager
def _without_debug_privilege() -> Iterator[None]:
    """Programs that are started here do not get SeDebugPrivilege: with it Windows opens every program, whatever its rights say. An
    ordinary account does not have it; in an account without UAC, as on a hosted runner, it is on in each program."""
    import ctypes
    from ctypes import wintypes

    class Privilege(ctypes.Structure):
        _fields_ = [("count", wintypes.DWORD), ("low", wintypes.DWORD), ("high", wintypes.LONG), ("attributes", wintypes.DWORD)]

    api, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    token, off, before, size = wintypes.HANDLE(), Privilege(count=1), Privilege(), wintypes.DWORD()
    assert api.OpenProcessToken(wintypes.HANDLE(kernel.GetCurrentProcess()), 0x28, ctypes.byref(token))  # ADJUST_PRIVILEGES, QUERY
    assert api.LookupPrivilegeValueW(None, "SeDebugPrivilege", ctypes.byref(off, Privilege.low.offset))
    try:
        assert api.AdjustTokenPrivileges(token, False, ctypes.byref(off), ctypes.sizeof(before), ctypes.byref(before), ctypes.byref(size))
        yield
    finally:
        if before.count:  # it was on
            api.AdjustTokenPrivileges(token, False, ctypes.byref(before), 0, None, None)
        kernel.CloseHandle(token)


@pytest.mark.parametrize("place", ["program", "runtime"])
def test_a_program_that_cannot_be_ended_is_named(program: Path, tmp_path: Path, place: str) -> None:
    path = program / "node" / "node.exe" if place == "program" else _server(program, tmp_path / "資料 home")
    foreign = tmp_path / "another" / "node.exe"
    shutil.copytree(program / "node", foreign.parent)
    running, other = _hanging(path), _hanging(foreign)
    try:
        for process in (running, other):
            _close_to_others(process)
        (program / "LICENSE").write_text("changed", encoding="ascii")
        with _without_debug_privilege():
            done = made.run(program / "pados-run.exe", "stop")
        said = done.stderr.decode("utf-8")
        assert done.returncode == 48 and f"{path.name} ({running.pid})" in said and f"({other.pid})" not in said
        assert f"({running.pid})" in (program / "pados-start.log").read_text(encoding="utf-8")
        assert running.poll() is None
    finally:
        for process in (running, other):
            process.kill()
            process.wait()


@pytest.mark.parametrize("text", ["", "version=1\r\n", "version=1\r\nhome=C:\\made-up\r\n", None], ids=["empty", "cut", "no end", "missing"])
def test_without_a_complete_record_nothing_starts_with_the_usual_data_folder(program: Path, tmp_path: Path, text: str | None) -> None:
    usual = tmp_path / "local"
    (usual / "PADOS").mkdir(parents=True)
    server = _hanging(_server(program, usual / "PADOS"))
    (program / "uninstall.exe").touch()
    try:
        assert made.run(program / "pados-run.exe", "start", LOCALAPPDATA=str(usual)).returncode == 7
        if text is None:
            (program / "install.txt").unlink()
        else:
            (program / "install.txt").write_text(text, encoding="utf-16")
        for words in (("pados-run.exe", "start"), ("PADOS.exe", "open", "--quiet"), ("pados-run.exe", "cli", "up"), ("pados-run.exe", "stop")):
            assert made.run(program / words[0], *words[1:], LOCALAPPDATA=str(usual)).returncode == 40, words
        assert server.poll() is None, "it may be that of another installation"
        assert "install.txt" in (program / "pados-start.log").read_text(encoding="utf-8")
    finally:
        server.kill()
        server.wait()


def test_a_data_folder_that_a_person_named_comes_before_the_one_beside_the_program(program: Path, tmp_path: Path) -> None:
    (program / "install.txt").unlink()
    (program / "PADOS-Data").mkdir()
    named = tmp_path / "named"
    named.mkdir()
    beside, other = _hanging(_server(program, program / "PADOS-Data")), _hanging(_server(program, named))
    try:
        (program / "cli" / "version.txt").write_text("changed", encoding="ascii")
        assert made.run(program / "pados-run.exe", "stop", PADOS_HOME=str(named)).returncode == 40
        assert beside.poll() is None and other.poll() is not None
    finally:
        for process in (beside, other):
            process.kill()
            process.wait()


@pytest.mark.parametrize("beside", [True, False], ids=["beside", "usual"])
def test_the_portable_version_stops_what_runs_from_its_own_data_folder(program: Path, tmp_path: Path, beside: bool) -> None:
    (program / "install.txt").unlink()
    usual = tmp_path / "local" / "PADOS"
    usual.mkdir(parents=True)
    if beside:
        (program / "PADOS-Data").mkdir()
    in_usual = _hanging(_server(program, usual))
    in_own = _hanging(_server(program, program / "PADOS-Data")) if beside else None
    try:
        (program / "cli" / "version.txt").write_text("changed", encoding="ascii")
        assert made.run(program / "pados-run.exe", "stop", LOCALAPPDATA=str(usual.parent)).returncode == 40
        assert (in_usual.poll() is None) is beside, "that of another PADOS stays"
        assert in_own is None or in_own.poll() is not None
    finally:
        for process in filter(None, (in_usual, in_own)):
            process.kill()
            process.wait()


def test_nothing_is_written_into_a_data_folder_beside_the_program(program: Path) -> None:
    """It can be the folder of somebody else, and its services.json can name any process of the family."""
    (program / "install.txt").unlink()
    home = program / "PADOS-Data"
    server, seen = _hanging(_server(program, home)), []
    (home / "state").mkdir()
    (home / "state" / "services.json").write_text(json.dumps({"pid": server.pid, "instance_id": "1" * 36}), encoding="utf-8")
    (program / "cli" / "version.txt").write_text("changed", encoding="ascii")
    stopping = subprocess.Popen([str(program / "pados-run.exe"), "stop"], env=made.CLEAN, stderr=subprocess.DEVNULL)
    try:
        while stopping.poll() is None:
            seen += [path.name for path in (home / "state").iterdir() if path.name != "services.json"]
            time.sleep(0.02)
        assert stopping.returncode == 40 and server.poll() is not None and seen == []
    finally:
        server.kill()
        server.wait()
