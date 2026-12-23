# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/linux/start-pados.sh against a stand-in checkout: a small server answers /health/ready."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="a Linux launcher")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "linux" / "start-pados.sh"
SERVER = '''import http.server, json, os, subprocess, sys
if {quit}: sys.exit(4)
subprocess.Popen(["sleep", "300"])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({report}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
http.server.HTTPServer((os.environ["PADOS_API_HOST"], int(os.environ["PADOS_API_PORT"])), H).serve_forever()
'''
REPORT = {"schema_version": "pados.health.v1", "kind": "readiness", "status": "ok"}


@pytest.fixture
def port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        return int(listener.getsockname()[1])


def _checkout(root: Path, *, report: dict[str, str] = REPORT, quit_early: bool = False) -> Path:
    package = root / "fake" / "pados" / "cli"
    package.mkdir(parents=True)
    (root / "fake" / "pados" / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "main.py").write_text(SERVER.format(quit=quit_early, report=report), encoding="utf-8")
    (root / ".venv" / "bin").mkdir(parents=True)
    python = root / ".venv" / "bin" / "python"
    python.write_text(f"#!/bin/sh\n[ \"$1\" = -I ] && shift && exec env PYTHONPATH={root}/fake {sys.executable} \"$@\"\n"
                      f"exec env PYTHONPATH={root}/fake {sys.executable} \"$@\"\n", encoding="utf-8")
    python.chmod(0o755)
    (root / ".env").write_text("PADOS_DB_PASSWORD=do-not-print\n", encoding="utf-8")
    (root / "scripts" / "linux").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts" / "linux")
    return root


def _run(root: Path, *arguments: object, wait: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(root / "scripts" / "linux" / SCRIPT.name), *map(str, arguments)], capture_output=True, text=True,
                          timeout=40, check=False, env={**os.environ, "PADOS_LAUNCHER_WAIT_SECONDS": str(wait)})


def _group(root: Path) -> int:
    return int((root / "runtime" / "local" / "pados-launcher.linux").read_text("utf-8").split()[1])


def _members(group: int) -> list[str]:
    """The running programs of the group. One that ended and only waits to be collected by its parent (Z) is not running."""
    listed = subprocess.run(["ps", "-eo", "pid=,pgid=,stat="], capture_output=True, text=True, check=True).stdout
    rows = [line.split() for line in listed.splitlines()]
    return [pid for pid, owner, state in rows if owner == str(group) and not state.startswith("Z")]


def test_start_status_and_stop_of_the_whole_group(tmp_path: Path, port: int) -> None:
    root = _checkout(tmp_path)
    started = _run(root, "start", "--no-web", "--api-port", port)
    assert started.returncode == 0 and f"API ready (ok): http://127.0.0.1:{port}" in started.stdout, started.stdout
    group = _group(root)
    assert len(_members(group)) >= 2  # the server and the child it started
    assert "api is running" in _run(root, "status", "--api-port", port).stdout
    again = _run(root, "--no-web", "--api-port", port)
    assert again.returncode == 1 and "already running" in again.stdout
    assert _run(root, "stop").returncode == 0 and _members(group) == []
    assert "do-not-print" not in started.stdout + again.stdout


@pytest.mark.parametrize("change", [{"kind": "liveness"}, {"schema_version": "other"}, {"status": "x\033[31m"}])
def test_another_program_is_not_taken_for_pados(tmp_path: Path, port: int, change: dict[str, str]) -> None:
    root = _checkout(tmp_path, report={**REPORT, **change})
    result = _run(root, "--no-web", "--api-port", port, wait=2)
    assert result.returncode == 1 and "Not ready after 2 s" in result.stdout and "\033" not in result.stdout
    assert not (root / "runtime" / "local" / "pados-launcher.linux").exists()


def test_a_program_that_ends_while_starting_is_reported(tmp_path: Path, port: int) -> None:
    started = time.monotonic()
    result = _run(_checkout(tmp_path, quit_early=True), "--no-web", "--api-port", port, wait=30)
    assert result.returncode == 1 and "ended while starting" in result.stdout and time.monotonic() - started < 10


def test_problems_are_listed_with_their_fix_and_nothing_starts(tmp_path: Path) -> None:
    root = _checkout(tmp_path)
    (root / ".env").unlink()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        result = _run(root, "--no-web", "--api-port", listener.getsockname()[1])
    assert result.returncode == 1 and "2 problem(s)" in result.stdout and "pados.cli.main init" in result.stdout
    assert not (root / "runtime").exists()


def test_a_reused_process_id_is_never_signalled(tmp_path: Path) -> None:
    root = _checkout(tmp_path)
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        state = root / "runtime" / "local" / "pados-launcher.linux"
        state.parent.mkdir(parents=True)
        state.write_text(f"api {other.pid} 1 8088\n", encoding="utf-8")
        assert _run(root, "stop").returncode == 0 and other.poll() is None
    finally:
        other.kill()


@pytest.mark.parametrize("arguments", [("--api-port", "x"), ("--api-port", "0"), ("--web-port", "$(id)"), ("restart",)])
def test_bad_arguments_are_refused(tmp_path: Path, arguments: tuple[str, ...]) -> None:
    result = _run(_checkout(tmp_path), *arguments)
    assert result.returncode == 1 and "FAIL" in result.stdout
