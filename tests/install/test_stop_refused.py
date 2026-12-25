# SPDX-License-Identifier: AGPL-3.0-only
"""A stop that is refused changes nothing: the server goes on. With the real command line and a stand-in for the server."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pados.connectivity.storage import store_lock
from pados.install import data_work, postgres_cli, postgres_users
from pados.install.home import config_file, ensure_layout

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node.js")

# Ends as the server does: by state/api.stop on Windows and by SIGTERM elsewhere. Before that it notes whether work on the data could
# begin in this moment.
SERVER = textwrap.dedent("""
    import signal, sys, time
    from pathlib import Path
    from pados.connectivity.storage import StoreLockTimeout, store_lock
    home = Path(sys.argv[1])
    asked = []
    signal.signal(signal.SIGTERM, lambda *_: asked.append(1))
    print("ready", flush=True)
    while not asked and not (home / "state" / "api.stop").exists():
        time.sleep(0.05)
    try:
        with store_lock(home / "state" / "data-work", timeout=0.5):
            free = "free"
    except StoreLockTimeout:
        free = "taken"
    (home / "data-work-at-the-end").write_text(free)
""")
WORK = textwrap.dedent("""
    import sys
    from pathlib import Path
    from pados.install.data_work import changing
    with changing(Path(sys.argv[1])):
        print("ready", flush=True)
        sys.stdin.readline()
        (Path(sys.argv[1]) / "work").write_text("finished")
""")


def _environment(home: Path) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if not name.startswith("PADOS_")}
    return {**kept, "PADOS_HOME": str(home), "PADOS_CLI_DEV_PYTHON": sys.executable, "PADOS_CLI_DEV_APP": str(ROOT),
            "PADOS_CLI_DEV_PYTHONPATH": str(ROOT / "src"), "PYTHONPATH": str(ROOT / "src")}


def _begin(home: Path, code: str, *more: str) -> subprocess.Popen[str]:
    process = subprocess.Popen([sys.executable, "-c", code, str(home), *more], env=_environment(home), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
    assert process.stdout is not None and process.stdout.readline() == "ready\n"
    return process


class Installation:
    def __init__(self, home: Path, managed: bool) -> None:
        self.home = home
        ensure_layout(home)
        config_file(home).write_text(f"PADOS_DB_MANAGED={str(managed).lower()}\n", encoding="utf-8")
        instance = str(uuid.uuid4())
        self.server = _begin(home, SERVER, instance, "pados.install")
        self.record = home / "state" / "services.json"
        self.record.write_text(json.dumps({"pid": self.server.pid, "instance_id": instance, "endpoint": "http://127.0.0.1:9", "logs": {}}),
                               encoding="utf-8")
        self.others: list[subprocess.Popen[str]] = []

    def down(self, *flags: str) -> dict[str, Any]:
        done = subprocess.run([str(NODE), str(ROOT / "packages" / "cli" / "bin" / "pados.js"), "down", *flags, "--json"], env=_environment(self.home),
                              capture_output=True, text=True, encoding="utf-8", timeout=300, check=False)
        answer: dict[str, Any] = json.loads(done.stdout)
        return {"exit": done.returncode, **answer}

    def is_untouched(self) -> bool:
        return self.server.poll() is None and self.record.is_file() and not (self.home / "state" / "api.stop").exists()

    def other(self, code: str) -> subprocess.Popen[str]:
        self.others.append(_begin(self.home, code))
        return self.others[-1]


@pytest.fixture(params=[True, False], ids=["own database", "database of the owner"])
def installation(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Installation]:
    one = Installation(tmp_path / "home", bool(request.param))
    yield one
    for process in (one.server, *one.others):
        process.kill()
        process.communicate()


def test_work_on_the_data_refuses_the_stop_before_anything_ends(installation: Installation) -> None:
    """For example ``pados restore`` into new databases, which does not need PADOS stopped."""
    work = installation.other(WORK)
    for flags in ((), ("--unless-in-use",)):
        answer = installation.down(*flags)
        assert (answer["exit"], answer["code"]) == (1, "DATABASE_WORK_RUNS")
        assert installation.is_untouched()
    work.communicate("go on\n", timeout=30)
    assert work.returncode == 0 and (installation.home / "work").read_text() == "finished", "the work was not disturbed"


def test_another_command_at_the_database(tmp_path: Path) -> None:
    one = Installation(tmp_path / "home", managed=True)
    other = one.other("print('ready', flush=True); input()")
    postgres_users.add(one.home, other.pid)
    try:
        answer = one.down("--unless-in-use")  # the setup, the uninstaller and "Stop PADOS"
        assert (answer["exit"], answer["code"]) == (1, "DATABASE_IN_USE") and one.is_untouched()
        answer = one.down()  # in a terminal the server ends, and the answer says that the database goes on
        assert (answer["exit"], answer["status"], answer["database"]) == (0, "STOPPED", "IN_USE")
        assert one.server.wait(30) is not None and not one.record.exists()
    finally:
        for process in (one.server, other):
            process.kill()
            process.communicate()


def test_a_stop_that_loses_its_caller_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_layout(tmp_path)
    config_file(tmp_path).write_text("PADOS_DB_MANAGED=true\n", encoding="utf-8")
    said: list[str] = []
    assert postgres_cli.stop_when_told(tmp_path, said.append, lambda: "")["status"] == "NOT_STOPPED"
    assert said == [postgres_cli.READY]
    with data_work.changing(tmp_path, wait=0):  # nothing is held any more
        pass
    monkeypatch.setattr(postgres_cli, "_STOP_WAIT_SECONDS", 0.2)
    with store_lock(tmp_path / "state" / "postgres"):  # another command starts or stops the server
        assert postgres_cli.stop_when_told(tmp_path, said.append, lambda: "go")["because"] == "DATA_WORK"
        assert postgres_cli.run("stop", tmp_path)["status"] == "IN_USE"
    assert len(said) == 1


def test_no_work_begins_while_the_server_ends(tmp_path: Path) -> None:
    one = Installation(tmp_path / "home", managed=False)
    try:
        answer = one.down()
        assert (answer["exit"], answer["status"], answer["database"]) == (0, "STOPPED", None)
        one.server.wait(30)
        assert (one.home / "data-work-at-the-end").read_text() == "taken"
        one.other(WORK)  # and afterwards it can
    finally:
        for process in (one.server, *one.others):
            process.kill()
            process.communicate()
