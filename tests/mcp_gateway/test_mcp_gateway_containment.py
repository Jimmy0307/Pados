"""Real processes: what a server gets, what it can cost, and that nothing of it is left."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from mcp_gateway_support import SERVER, register

from pados.extensions.store import ExtensionError
from pados.mcp_gateway.connect import call_tool, discover
from pados.mcp_gateway.model import PinnedTool
from pados.mcp_gateway.registry import ServerStore


def tool(tmp_path: Path, name: str = "add") -> PinnedTool:
    store = ServerStore(tmp_path / "reference")
    register(store)
    found = discover(store, "fake").tool(name)
    assert found is not None
    return found


def servers() -> list[int]:
    found = []
    for process in psutil.process_iter(["cmdline"]):
        line = process.info["cmdline"] or []
        if str(SERVER) in line or line[-1:] == ["import time; time.sleep(600)"]:
            found.append(process.pid)
    return found


def lives(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@pytest.mark.parametrize(("mode", "seconds", "code"), [
    ("hang", 6, "MCP_TIMEOUT"), ("huge", 30, "MCP_RESULT_TOO_LARGE"), ("noise", 30, "MCP_MALFORMED"),
    ("version", 30, "MCP_PROTOCOL_VERSION_UNSUPPORTED"), ("duplicate", 30, "MCP_TOOL_NAME_DUPLICATE"),
])
def test_bad_servers_end_with_a_closed_code(tmp_path: Path, mode: str, seconds: float, code: str) -> None:
    pinned = tool(tmp_path)
    entry = register(ServerStore(tmp_path / "store"), mode)
    started = time.monotonic()
    with pytest.raises(ExtensionError) as caught:
        call_tool(entry, pinned, {"a": 1, "b": 1}, seconds)
    assert caught.value.code == code and time.monotonic() - started < seconds + 25
    assert servers() == []


def test_a_process_the_server_started_ends_with_the_call(tmp_path: Path) -> None:
    pinned = tool(tmp_path)
    entry = register(ServerStore(tmp_path / "store"), "child")
    assert call_tool(entry, pinned, {"a": 1, "b": 1}, 30)["structured"] == {"sum": 2}
    assert servers() == []


def test_the_server_and_what_it_started_end_with_a_killed_pados(tmp_path: Path) -> None:
    """The server hangs in a call, and a process it started has left its session and lost its parent."""
    code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1])\n"
            "import os, test_mcp_gateway_containment as t\n"
            "folder = Path(sys.argv[2]); pinned = t.tool(folder); entry = t.register(t.ServerStore(folder / 'store'), 'leaves')\n"
            "print(os.getpid(), flush=True); t.call_tool(entry, pinned, {'a': 1, 'b': 1}, 300)")
    with subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).parent), str(tmp_path)], stdout=subprocess.PIPE,
                          text=True) as parent:
        try:
            assert parent.stdout is not None
            pados = psutil.Process(int(parent.stdout.readline()))
            before, deadline = [], time.monotonic() + 30
            while len(before) < 2 and time.monotonic() < deadline:
                time.sleep(0.1)
                before = servers()
            # Opened before the kill: afterwards a process may end between the moment it is listed and the moment it is opened.
            tree = {*pados.children(recursive=True), *map(psutil.Process, before)}
            assert len(before) >= 2 and pados.is_running()
            pados.kill()
            deadline = time.monotonic() + 10
            _, left = psutil.wait_procs(tree, timeout=10)
            while servers() and time.monotonic() < deadline:  # one that started while PADOS was being killed
                time.sleep(0.1)
            assert [item for item in left if lives(item)] == [] and servers() == []
        finally:
            for pid in servers():
                psutil.Process(pid).kill()
            parent.kill()


def test_the_server_sees_only_named_variables_and_cannot_echo_a_value(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_KEY", "correct-horse-battery")
    monkeypatch.setenv("SOMETHING_PRIVATE", "x")
    entry = register(ServerStore(tmp_path / "store"), env_names=("MY_KEY",))
    result = call_tool(entry, tool(tmp_path, "environment"), {}, 30)
    names = {name.upper() for name in json.loads(result["content"][0]["text"])}
    assert names <= {"MY_KEY", "PATH", "SYSTEMROOT", "WINDIR", "LC_CTYPE", "PWD", "SHLVL", "_"} and "MY_KEY" in names
    assert result["structured"] == {"given": "[REDACTED]"}


def test_a_missing_variable_stops_the_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MY_KEY", raising=False)
    entry = register(ServerStore(tmp_path / "store"), env_names=("MY_KEY",))
    with pytest.raises(ExtensionError, match="MCP_SERVER_ENV_MISSING"):
        call_tool(entry, tool(tmp_path), {"a": 1, "b": 1}, 30)
