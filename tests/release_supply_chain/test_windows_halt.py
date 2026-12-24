# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS can be stopped when a file of it is damaged: by the start programs themselves, without its Python, Node or pg_ctl, and only
what belongs to this installation. The database is a real one when this checkout has the private PostgreSQL."""
from __future__ import annotations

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
    root = Path(shutil.copytree(stage, tmp_path / "程式 folder"))
    (tmp_path / "資料 home" / "state").mkdir(parents=True)
    (root / "install.txt").write_text(f"version=1\r\nhome={tmp_path / '資料 home'}\r\n", encoding="utf-16")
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


@pytest.mark.parametrize("words", [("PADOS.exe", "stop", "--quiet"), ("pados-run.exe", "cli", "down"), ("PADOS.exe", "delete-data", "--yes", "--quiet")])
def test_each_way_to_stop_works_and_no_other_command_stops(program: Path, words: tuple[str, ...]) -> None:
    running = _hanging(program / "node" / "node.exe")
    try:
        (program / "LICENSE").write_text("changed", encoding="ascii")
        for other in (("cli", "status"), ("status",), ("start", "--quiet"), ("cli", "backup", "down")):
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
        (tools / "pg_ctl.exe").write_bytes(b"MZ")  # the program that usually stops it
        assert made.run(program / "pados-run.exe", "stop", seconds=120).returncode == 40
        assert not psutil.pid_exists(pid) and not (data / "postmaster.pid").exists()
        assert "database system is shut down" in log.read_text(encoding="utf-8", errors="replace")
    finally:
        if psutil.pid_exists(pid):
            psutil.Process(pid).kill()


def test_at_the_limit_a_server_that_is_up_stays(program: Path) -> None:
    """The program that shows a page or a question can wait for days; only that program is ended then."""
    done = made.run(program / "pados-run.exe", "--limit", "2", "start", STAND_IN="server")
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
