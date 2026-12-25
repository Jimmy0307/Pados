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
    found = []
    for name in ("postgres", "data-work"):
        try:
            with store_lock(home / "state" / name, timeout=0.5):
                found.append(name + " free")
        except StoreLockTimeout:
            found.append(name + " taken")
    (home / "at-the-end").write_text(", ".join(found))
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


# Stands in for the runtime. `go` notes that the server had ended when the word came.
READY_THEN = """
import json, os, sys
from pathlib import Path
home = Path(os.environ["PADOS_HOME"])
if "--when-told" in sys.argv:
    print("READY", flush=True)
    word = sys.stdin.readline().strip()
    (home / "told").write_text(f"{word} {(home / 'at-the-end').is_file()}")
    ANSWER
"""
STOPPED = 'print(json.dumps({"ok": True, "managed": True, "status": "STOPPED"}))'


def _runtime(folder: Path, main: str, knows: bool = True) -> Path:
    package = folder / "src" / "pados" / "install"
    package.mkdir(parents=True)
    for name in (package.parent, package):
        (name / "__init__.py").touch()
    (package / "__main__.py").write_text(main, encoding="utf-8")
    (package / "postgres_cli.py").write_text("def stop_when_told(): ...\n" if knows else "", encoding="utf-8")
    return folder


def _environment(home: Path, runtime: Path = ROOT) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if not name.startswith("PADOS_")}
    return {**kept, "PADOS_HOME": str(home), "PADOS_CLI_DEV_PYTHON": sys.executable, "PADOS_CLI_DEV_APP": str(runtime),
            "PADOS_CLI_DEV_PYTHONPATH": str(runtime / "src"), "PYTHONPATH": str(ROOT / "src")}


def _begin(home: Path, code: str, *more: str) -> subprocess.Popen[str]:
    process = subprocess.Popen([sys.executable, "-c", code, str(home), *more], env=_environment(home), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
    assert process.stdout is not None and process.stdout.readline() == "ready\n"
    return process


class Installation:
    def __init__(self, home: Path, managed: bool) -> None:
        self.home, self.runtime = home, ROOT
        self.more: dict[str, str] = {}
        ensure_layout(home)
        config_file(home).write_text(f"PADOS_DB_MANAGED={str(managed).lower()}\n", encoding="utf-8")
        instance = str(uuid.uuid4())
        self.server = _begin(home, SERVER, instance, "pados.install")
        postgres_users.add(home, self.server.pid)  # as serve.py does: PADOS itself is no other command
        self.record = home / "state" / "services.json"
        self.record.write_text(json.dumps({"pid": self.server.pid, "instance_id": instance, "endpoint": "http://127.0.0.1:9", "logs": {}}),
                               encoding="utf-8")
        self.others: list[subprocess.Popen[str]] = []

    def down(self, *flags: str) -> dict[str, Any]:
        done = subprocess.run([str(NODE), str(ROOT / "packages" / "cli" / "bin" / "pados.js"), "down", *flags, "--json"], env={**_environment(self.home, self.runtime), **self.more},
                              capture_output=True, text=True, encoding="utf-8", timeout=300, check=False)
        answer: dict[str, Any] = json.loads(done.stdout)
        return {"exit": done.returncode, **answer}

    def is_untouched(self) -> bool:
        return self.server.poll() is None and self.record.is_file() and not (self.home / "state" / "api.stop").exists()

    def end(self) -> None:
        for process in (self.server, *self.others):
            process.kill()
            process.communicate()

    def other(self, code: str) -> subprocess.Popen[str]:
        self.others.append(_begin(self.home, code))
        return self.others[-1]


@pytest.fixture(params=[True, False], ids=["own database", "database of the owner"])
def installation(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Installation]:
    one = Installation(tmp_path / "home", bool(request.param))
    yield one
    one.end()


@pytest.fixture
def private(tmp_path: Path) -> Iterator[Installation]:
    one = Installation(tmp_path / "home", managed=True)
    yield one
    one.end()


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
        assert postgres_cli.stop_when_told(tmp_path, said.append, lambda: "go")["because"] == "SERVER_BUSY"
        assert postgres_cli.run("stop", tmp_path)["status"] == "IN_USE"
    assert len(said) == 1


def test_no_work_begins_while_the_server_ends(tmp_path: Path) -> None:
    one = Installation(tmp_path / "home", managed=False)
    try:
        answer = one.down()
        assert (answer["exit"], answer["status"], answer["database"]) == (0, "STOPPED", None)
        one.server.wait(30)
        assert (one.home / "at-the-end").read_text() == "postgres taken, data-work taken", "a start of the database waits, too"
        one.other(WORK)  # and afterwards it can
    finally:
        for process in (one.server, *one.others):
            process.kill()
            process.communicate()


@pytest.mark.parametrize("content", [None, "PADOS_DB_MANAGED=true\n".encode("utf-16"), b"no value\n", b""], ids=["missing", "UTF-16", "damaged", "empty"])
def test_without_a_readable_configuration_pados_can_be_stopped(private: Installation, content: bytes | None) -> None:
    config_file(private.home).unlink()
    if content is not None:
        config_file(private.home).write_bytes(content)
    answer = private.down("--unless-in-use")
    assert (answer["exit"], answer.get("status")) == (0, "STOPPED"), answer
    assert private.server.wait(30) is not None
    assert (private.home / "at-the-end").read_text() == "postgres taken, data-work taken"


def test_without_a_readable_configuration_work_on_the_data_still_refuses(private: Installation, monkeypatch: pytest.MonkeyPatch) -> None:
    config_file(private.home).unlink()
    monkeypatch.setattr(postgres_cli, "_STOP_WAIT_SECONDS", 0.2)
    with data_work.changing(private.home):
        assert postgres_cli.stop_when_told(private.home, lambda _: None, lambda: "go")["because"] == "DATA_WORK"


def test_without_a_readable_configuration_its_own_running_server_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Server:
        running = True

        def process(self) -> tuple[int, int] | None:
            return (1, 2) if self.running else None

        def stop(self) -> bool:
            was, self.running = self.running, False
            return was

    server = Server()
    ensure_layout(tmp_path)
    monkeypatch.setattr(postgres_cli.local_postgres, "cluster", lambda home: server)
    for expected in ({"managed": True, "status": "STOPPED"}, {"managed": False, "status": "NOT_MANAGED"}):
        assert postgres_cli.stop_when_told(tmp_path, lambda _: None, lambda: "go") == expected
    server.running = True  # and after PADOS ended by itself
    for expected in ({"managed": True, "status": "STOPPED"}, {"managed": False, "status": "NOT_MANAGED"}):
        assert postgres_cli.run("stop", tmp_path, os.getpid()) == expected
    server.running = True
    config_file(tmp_path).write_text("# nothing\n", encoding="utf-8")
    assert postgres_cli.run("stop", tmp_path)["status"] == "STOPPED", "an empty file says as little as a missing one"
    server.running = True
    config_file(tmp_path).write_text("PADOS_DB_HOST=db.example\n", encoding="utf-8")
    assert postgres_cli.run("stop", tmp_path)["status"] == "NOT_MANAGED" and server.running, "the owner's own database"


@pytest.mark.parametrize(("message", "code"), [("ConfigFileError", None), ("UnicodeDecodeError", None), ("PermissionError", "PRIVATE_DATABASE_FAILED")])
def test_an_older_runtime_that_cannot_read_the_configuration(private: Installation, tmp_path: Path, message: str, code: str | None) -> None:
    """It fails on every stop. That must not refuse the setup that brings the newer one; another fault of the database is still told."""
    private.end()
    private.record.unlink()
    config_file(private.home).unlink()
    failed = f'print(json.dumps({{"ok": False, "code": "INTERNAL_ERROR", "message": "{message}"}})); sys.exit(1)'
    private.runtime = _runtime(tmp_path / "app", f"import json, sys; {failed}", knows=False)
    answer = private.down("--unless-in-use")
    assert answer.get("code") == code and answer["exit"] == (1 if code else 0), answer


@pytest.mark.parametrize("content", [None, "PADOS_DB_MANAGED=true\n".encode("utf-16"), b""], ids=["missing", "UTF-16", "empty"])
def test_the_database_that_outlived_pados_is_stopped_without_a_readable_configuration(private: Installation, tmp_path: Path,
                                                                                     content: bytes | None) -> None:
    private.end()
    private.record.unlink()
    config_file(private.home).unlink()
    if content is not None:
        config_file(private.home).write_bytes(content)
    private.runtime = _runtime(tmp_path / "app", f"import json; {STOPPED}")
    answer = private.down("--unless-in-use")
    assert (answer["exit"], answer["status"], answer["database"]) == (0, "NOT_RUNNING", "STOPPED"), answer


def test_pados_itself_is_no_other_command(private: Installation, tmp_path: Path) -> None:
    """The usual stop, with the real runtime: the server has a mark as a user of its private database."""
    component = tmp_path / "postgres"
    component.mkdir()
    (component / "component.json").write_text(json.dumps({"postgresql": {"version": "18.7"}, "files": {"digest": "0"}}), encoding="utf-8")
    private.more = {"PADOS_POSTGRES_DIR": str(component)}
    assert postgres_users.living(private.home) == [private.server.pid]
    answer = private.down("--unless-in-use")
    assert (answer["exit"], answer.get("status"), answer.get("database")) == (0, "STOPPED", "NOT_RUNNING"), answer
    assert (private.home / "at-the-end").read_text() == "postgres taken, data-work taken"


def test_the_mark_of_the_real_server_is_its_own_process(tmp_path: Path) -> None:
    """serve.py itself writes the mark. The stop knows only the process id that the command line got when it started the server."""
    home, instance = tmp_path / "home", str(uuid.uuid4())
    ensure_layout(home)
    config_file(home).write_text("PADOS_DB_MANAGED=true\n", encoding="utf-8")
    code = ("import sys, time; from pathlib import Path; from pados.install import serve\n"
            "def stand_in(settings, instance_id, home):\n"
            "    print('ready', flush=True)\n"
            "    while not (home / 'state' / 'api.stop').exists(): time.sleep(0.05)\n"
            "serve._serve = stand_in\n"
            "serve.run(sys.argv[2], Path(sys.argv[1]))\n")
    # The interpreter itself, as in an installation: python.exe of a virtual environment starts another process on Windows.
    python = getattr(sys, "_base_executable", sys.executable)
    environment = {**_environment(home), "PADOS_DB_MANAGED": "true", "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), *filter(None, sys.path)])}
    server = subprocess.Popen([python, "-c", code, str(home), instance, "pados.install"], env=environment, stdout=subprocess.PIPE, text=True)
    try:
        assert server.stdout is not None and server.stdout.readline() == "ready\n"
        assert postgres_users.living(home) == [server.pid]
        assert postgres_cli.stop_when_told(home, lambda _: None, lambda: "", server.pid)["status"] == "NOT_STOPPED", "not refused"
        assert postgres_cli.stop_when_told(home, lambda _: None, lambda: "")["because"] == "ANOTHER_COMMAND"
    finally:
        server.kill()
        server.communicate()


def test_the_managed_database_stops_after_the_server(private: Installation, tmp_path: Path) -> None:
    private.runtime = _runtime(tmp_path / "app", READY_THEN.replace("ANSWER", STOPPED))
    answer = private.down("--unless-in-use")
    assert (answer["exit"], answer["status"], answer["database"]) == (0, "STOPPED", "STOPPED")
    assert (private.home / "told").read_text() == "go True"


@pytest.mark.parametrize("main", [READY_THEN.replace("ANSWER", "sys.exit(3)"), "import sys; sys.exit(3)"], ids=["after the word", "never"])
def test_a_runtime_without_an_answer(private: Installation, tmp_path: Path, main: str) -> None:
    """The server ends all the same: a damaged Python must not make it impossible. The answer says what is stopped and what is not."""
    private.runtime = _runtime(tmp_path / "app", main)
    answer = private.down()
    assert (answer["exit"], answer["code"]) == (1, "RUNTIME_COMMAND_FAILED") and "PADOS is stopped" in answer["cause"], answer
    assert private.server.wait(30) is not None


def test_an_older_runtime_stops_as_it_did(private: Installation, tmp_path: Path) -> None:
    private.runtime = _runtime(tmp_path / "app", f"import json, sys; assert '--when-told' not in sys.argv; {STOPPED}", knows=False)
    answer = private.down("--unless-in-use")
    assert (answer["exit"], answer["status"], answer["database"]) == (0, "STOPPED", "STOPPED")
