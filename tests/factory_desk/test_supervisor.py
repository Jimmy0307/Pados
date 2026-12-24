# SPDX-License-Identifier: AGPL-3.0-only
"""The supervisor: one process for each started run, again after a restart, and never one that nobody asked for."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from pados.config import Settings
from pados.dev_factory import control, supervised
from pados.dev_factory.plan import FactoryError
from pados.factory_desk import supervisor as module
from pados.factory_desk.supervisor import PROCESS_FAILED, FactorySupervisor

RUN, OTHER = "20261224-0a1b2c3d", "20261224-0a1b2c3e"
ENDED = 'print(\'{"outcome": "ENDED", "status": "WAITING_FOR_DECISION"}\')'
# Works until its lifeline closes or a person asks it to stop, like the real one.
WORKS = """
import json, pathlib, sys, threading, time
gone = threading.Event()
threading.Thread(target=lambda: (sys.stdin.buffer.raw.read(1), gone.set()), daemon=True).start()
while not gone.is_set() and json.loads(pathlib.Path("control.json").read_text())["wanted"] == "RUN":
    time.sleep(0.02)
print(json.dumps({"outcome": "ENDED", "status": "STOPPED", "stopped_by": "SERVER_STOPPING" if gone.is_set() else "STOP_REQUESTED"}))
"""


class Bench:
    def __init__(self, root: Path) -> None:
        self.root, self.begun, self.servers, self.program = root, list[str](), list[FactorySupervisor](), ENDED

    def run(self, name: str = RUN) -> Path:
        (self.root / name).mkdir(parents=True, exist_ok=True)
        return self.root / name

    def spawn(self, directory: Path) -> subprocess.Popen[bytes]:
        self.begun.append(directory.name)
        return subprocess.Popen([sys.executable, "-c", self.program], cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def server(self) -> FactorySupervisor:
        made = FactorySupervisor(lambda: self.root, start_process=self.spawn, scan_seconds=0.03)
        self.servers.append(made)
        made.start()
        return made


def until(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 30
    while not done():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.02)


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bench]:
    monkeypatch.setattr(module, "RETRY_FIRST", 0.02)
    monkeypatch.setattr(module, "OTHER_PROCESS_SECONDS", 0.05)
    monkeypatch.setattr(module, "DATABASE_SECONDS", 0.05)
    made = Bench(tmp_path / "factory")
    yield made
    for one in made.servers:
        one.stop()


def test_nothing_starts_that_nobody_asked_for(bench: Bench) -> None:
    bench.run()
    control.want(bench.run(OTHER), control.STOP)
    (bench.root / "not-a-run").mkdir()
    control.want(bench.root / "not-a-run", control.RUN)
    bench.server()
    time.sleep(0.3)
    assert bench.begun == []


def test_a_run_that_ends_is_not_started_again(bench: Bench) -> None:
    control.want(bench.run(), control.RUN)
    server = bench.server()
    until(lambda: control.read(bench.run()).wanted == control.NONE)
    time.sleep(0.2)
    assert bench.begun == [RUN] and server.about(RUN) is None and control.read(bench.run()).code is None


def test_a_stop_reaches_the_process_and_a_new_start_begins_a_new_one(bench: Bench) -> None:
    bench.program = WORKS
    control.want(bench.run(), control.RUN)
    server = bench.server()
    until(lambda: server.about(RUN) == "WORKING")
    control.want(bench.run(), control.STOP)
    until(lambda: server.about(RUN) is None)
    assert control.read(bench.run()).wanted == control.STOP
    control.want(bench.run(), control.RUN)
    until(lambda: server.about(RUN) == "WORKING")
    assert bench.begun == [RUN, RUN]


def test_the_next_server_goes_on_with_what_the_last_one_left(bench: Bench) -> None:
    bench.program = WORKS
    control.want(bench.run(), control.RUN)
    first = bench.server()
    until(lambda: first.about(RUN) == "WORKING")
    first.stop()
    assert first.state() == "STOPPED" and control.read(bench.run()).wanted == control.RUN
    second = bench.server()
    until(lambda: second.about(RUN) == "WORKING")
    assert bench.begun == [RUN, RUN]


def test_one_run_at_a_time_and_the_other_says_that_it_waits(bench: Bench) -> None:
    bench.program = WORKS
    control.want(bench.run(), control.RUN)
    control.want(bench.run(OTHER), control.RUN)
    server = bench.server()
    until(lambda: server.about(OTHER) == "QUEUED")
    assert (server.about(RUN), bench.begun) == ("WORKING", [RUN])
    control.want(bench.run(), control.STOP)
    until(lambda: server.about(OTHER) == "WORKING")


@pytest.mark.parametrize(("code", "state"), [("RUN_ALREADY_ACTIVE", "OTHER_PROCESS"), ("PROJECT_LEVEL_UNREADABLE", "NO_DATABASE")])
def test_a_run_that_only_has_to_wait_is_tried_later(bench: Bench, code: str, state: str) -> None:
    bench.program = f'print(\'{{"outcome": "REFUSED", "code": "{code}"}}\')'
    control.want(bench.run(), control.RUN)
    server = bench.server()
    until(lambda: server.about(RUN) == state)
    bench.program = ENDED
    until(lambda: control.read(bench.run()).wanted == control.NONE)


@pytest.mark.parametrize(("program", "times", "code"), [
    ('print(\'{"outcome": "REFUSED", "code": "PROGRAM_NOT_THE_APPROVED_ONE"}\')', 1, "PROGRAM_NOT_THE_APPROVED_ONE"),
    ("raise SystemExit(3)", module.GIVE_UP_AFTER, PROCESS_FAILED), ("print('[]')", module.GIVE_UP_AFTER, PROCESS_FAILED)])
def test_a_refusal_and_a_repeated_crash_are_shown_and_not_repeated(bench: Bench, program: str, times: int, code: str) -> None:
    bench.program = program
    control.want(bench.run(), control.RUN)
    bench.server()
    until(lambda: control.read(bench.run()).wanted == control.NONE)
    time.sleep(0.2)
    assert (len(bench.begun), control.read(bench.run()).code) == (times, code)


def test_a_process_that_does_not_stop_is_ended(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "STOP_SECONDS", 0.1)
    bench.program = "import time; time.sleep(60)"
    control.want(bench.run(), control.RUN)
    server = bench.server()
    until(lambda: server.about(RUN) == "WORKING")
    control.want(bench.run(), control.DISCARDED)
    until(lambda: server.about(RUN) is None)
    assert control.read(bench.run()).wanted == control.DISCARDED


def test_switched_off_it_does_nothing_and_says_so(bench: Bench) -> None:
    control.want(bench.run(), control.RUN)
    off = FactorySupervisor(lambda: bench.root, enabled=False, start_process=bench.spawn)
    off.start()
    assert off.state() == "OFF" and bench.begun == []
    off.stop()


def test_the_process_does_not_get_the_servers_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PADOS_DB_PASSWORD", "PADOS_CONTROL_TOKEN", "SOME_API_KEY"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("PADOS_HOME", "/srv/home")
    passed = module._environment()
    assert passed["PADOS_HOME"] == "/srv/home" and not {"PADOS_DB_PASSWORD", "PADOS_CONTROL_TOKEN", "SOME_API_KEY"} & set(passed)


def test_the_process_works_with_the_settings_of_the_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The server may have them from a file in its own folder, and a relative folder means the server's."""
    server, elsewhere = tmp_path / "server", tmp_path / "elsewhere"
    server.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(server)
    settings = Settings(_env_file=None, PADOS_EXTENSIONS_DIR="local/ext", PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION="INTERNAL",
                        PADOS_DB_PASSWORD="synthetic")
    line = supervised.handover(settings)
    monkeypatch.chdir(elsewhere)
    reading, writing = os.pipe()
    try:
        os.write(writing, line)
        told = supervised._told(reading)
    finally:
        os.close(reading)
        os.close(writing)
    assert Path(told.extensions_dir) == server / "local" / "ext" and told.product_loop_cloud_max_classification == "INTERNAL"
    assert told.db_password == "synthetic" and b"TOKEN" not in line.upper()  # nothing of the server's other secrets


def test_an_input_line_that_cannot_be_used_is_a_refusal() -> None:
    for line in (b"", b"{}\n", b"[]\n", b"text\n"):
        reading, writing = os.pipe()
        os.write(writing, line)
        os.close(writing)
        with pytest.raises(FactoryError, match="^PROJECT_LEVEL_UNREADABLE$"):
            supervised._told(reading)
        os.close(reading)


def test_the_process_is_told_the_whole_folder_of_the_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "PROGRAM", ("-c", "import sys; print(*sys.argv[1:], sep='|')"))
    directory = Path("home") / "factory" / RUN
    directory.mkdir(parents=True)
    process = module.spawn(directory, Settings(_env_file=None))
    assert process.communicate(timeout=60)[0].decode().strip().split("|") == [RUN, str((tmp_path / "home" / "factory").resolve())]
    for wrong in ([RUN], [RUN, "factory"], ["..", str(tmp_path)]):
        assert supervised.main(wrong) == 2  # nothing is guessed
