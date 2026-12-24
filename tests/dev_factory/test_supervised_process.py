# SPDX-License-Identifier: AGPL-3.0-only
"""The whole way with real processes: supervisor, its worker process, the real sandbox and Git. Only the agents are fakes."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psutil
import pytest
from factory_support import git, make_repository, plan, task

from pados.config import Settings
from pados.dev_factory import control
from pados.dev_factory.runner import Factory
from pados.factory_desk import supervisor
from pados.factory_desk.supervisor import FactorySupervisor

RUN = "20261224-0a1b2c3d"
PYTHON = str(getattr(sys, "_base_executable", sys.executable)) if sys.platform == "win32" else sys.executable
NO_SANDBOX = {"SANDBOX_TOOLS_MISSING", "SANDBOX_SCOPE_NOT_CONFIRMED", "SANDBOX_SETUP_FAILED"}


def install_fakes(folder: Path) -> Path:
    folder.mkdir()
    shutil.copy(Path(__file__).with_name("fake_agents.py"), folder)
    for name in ("codex", "claude"):
        if sys.platform == "win32":
            (folder / f"{name}.cmd").write_text(f'@"{sys.executable}" "%~dp0fake_agents.py" {name} %*\n', encoding="utf-8")
        else:
            (folder / name).write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/fake_agents.py" {name} "$@"\n', encoding="utf-8")
            (folder / name).chmod(0o755)
    return folder


def until(done: Callable[[], bool], seconds: float = 150) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.1)


@pytest.fixture
def servers() -> Iterator[list[FactorySupervisor]]:
    made: list[FactorySupervisor] = []
    yield made
    for one in made:
        one.stop()


@pytest.fixture
def fakes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = install_fakes(tmp_path / "programs")
    monkeypatch.setenv("PATH", os.pathsep.join([str(folder), os.environ["PATH"]]))
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(supervisor, "PROGRAM", (str(Path(__file__).with_name("supervised_without_database.py")),))
    return folder


def serve(root: Path, servers: list[FactorySupervisor]) -> FactorySupervisor:
    def start(directory: Path) -> subprocess.Popen[bytes]:
        return supervisor.spawn(directory, Settings(_env_file=None, PADOS_DB_PASSWORD="synthetic-from-the-server"))

    made = FactorySupervisor(lambda: root, scan_seconds=0.1, start_process=start)
    servers.append(made)
    made.start()
    return made


def test_a_started_run_is_stopped_taken_up_by_the_next_server_and_finished(tmp_path: Path, fakes: Path, servers: list[FactorySupervisor]) -> None:
    repository, root = make_repository(tmp_path / "repo"), tmp_path / "home" / "factory"
    made, approved = Factory(root / RUN, Settings(_env_file=None)), plan(repository, task("one", "a.py"), python=PYTHON)
    made.start(approved, approved_digest=approved.digest, approved_by="test")
    (fakes / "SLOW").touch()
    control.want(made.journal.directory, control.RUN)
    first = serve(root, servers)
    until(lambda: (fakes / "WORKING").exists() or control.read(made.journal.directory).code is not None)
    if (code := control.read(made.journal.directory).code) in NO_SANDBOX:
        pytest.skip(f"this host cannot provide the sandbox: {code}")
    assert code is None
    begun = time.monotonic()
    first.stop()  # the server goes down while an agent works
    assert time.monotonic() - begun < 20
    state = made.journal.state()["tasks"]["one"]
    assert (state["status"], state["attempts"], control.read(made.journal.directory).wanted) == ("PENDING", 0, control.RUN)
    (fakes / "SLOW").unlink()
    serve(root, servers)
    until(lambda: control.read(made.journal.directory).wanted == control.NONE)
    assert control.read(made.journal.directory).code is None and made.summary()["status"] == "FINISHED_FOR_HUMAN_REVIEW"
    assert git(repository, "show", f"pados-factory/{RUN}/main:a.py") == "A = 1"
    assert [item["event"] for item in made.journal.events()].count("RUN_STOPPED") == 1


def test_a_level_raised_while_the_server_was_down_sends_nothing_after_the_restart(tmp_path: Path, fakes: Path,
                                                                                servers: list[FactorySupervisor]) -> None:
    repository, root = make_repository(tmp_path / "repo"), tmp_path / "home" / "factory"
    made, approved = Factory(root / RUN, Settings(_env_file=None)), plan(repository, task("one", "a.py"), python=PYTHON)
    made.start(approved, approved_digest=approved.digest, approved_by="test")
    control.want(made.journal.directory, control.RUN)
    (made.journal.directory / "RAISED").touch()
    serve(root, servers)
    until(lambda: control.read(made.journal.directory).code is not None)
    wish = control.read(made.journal.directory)
    assert (wish.wanted, wish.code, made.journal.state()["agent_calls"]) == (control.NONE, "PROJECT_LEVEL_RAISED", 0)


def test_nothing_survives_a_server_that_is_killed(tmp_path: Path, fakes: Path) -> None:
    repository, root = make_repository(tmp_path / "repo"), tmp_path / "home" / "factory"
    made, approved = Factory(root / RUN, Settings(_env_file=None)), plan(repository, task("one", "a.py"), python=PYTHON)
    made.start(approved, approved_digest=approved.digest, approved_by="test")
    (fakes / "SLOW").touch()
    control.want(made.journal.directory, control.RUN)
    server = subprocess.Popen([sys.executable, str(Path(__file__).with_name("server_to_kill.py")), str(root)], stdin=subprocess.DEVNULL)
    below: list[psutil.Process] = []
    try:
        until(lambda: (fakes / "WORKING").exists() or (control.read(made.journal.directory).code is not None))
        if (code := control.read(made.journal.directory).code) in NO_SANDBOX:
            pytest.skip(f"this host cannot provide the sandbox: {code}")
        assert code is None
        killed = psutil.Process(int((root / "server.pid").read_text(encoding="utf-8")))
        below = killed.children(recursive=True)
        assert any("fake_agents.py" in " ".join(item.cmdline()) for item in below)
        killed.kill()  # no lifespan, no goodbye
        _, alive = psutil.wait_procs(below, timeout=60)
        assert alive == []
    finally:
        for item in below:
            if item.is_running():
                item.kill()
        server.kill()
        server.wait(10)
    assert made.journal.state()["tasks"]["one"]["status"] in ("PENDING", "WORKING")
    assert control.read(made.journal.directory).wanted == control.RUN  # the next server goes on
