from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from mcp_gateway_support import PROJECT, PYTHON, SERVER, register

from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.mcp_gateway.connect import call_tool, discover
from pados.mcp_gateway.model import McpServerEntry
from pados.mcp_gateway.registry import ServerStore, usable

ROOT = "C:\\" if sys.platform == "win32" else "/"


def refused(call: Any, *args: Any, **kwargs: Any) -> str:
    with pytest.raises(ExtensionError) as caught:
        call(*args, **kwargs)
    return caught.value.code


def approved(store: ServerStore, name: str = "add") -> McpServerEntry:
    entry = discover(store, "fake")
    tool = entry.tool(name)
    assert tool is not None
    store.approve_tool("fake", name, tool.digest)
    return store.get("fake")


@pytest.mark.parametrize(("change", "code"), [
    ({"command": ("python", "x.py")}, "MCP_SERVER_COMMAND_MUST_BE_ABSOLUTE"),
    ({"command": ("\\\\host\\share\\x.exe",)}, "MCP_SERVER_COMMAND_MUST_BE_ABSOLUTE"),
    ({"command": (f"{ROOT}nodejs{'/'}npx", "some-server")}, "MCP_SERVER_COMMAND_IS_A_SHELL_OR_INSTALLER"),
    ({"command": (f"{ROOT}Windows/System32/cmd.exe", "/c", "x")}, "MCP_SERVER_COMMAND_IS_A_SHELL_OR_INSTALLER"),
    ({"command": (f"{ROOT}tools/server.cmd",)}, "MCP_SERVER_COMMAND_IS_A_SHELL_OR_INSTALLER"),
    ({"command": (f"{ROOT}not/there.exe",)}, "MCP_SERVER_PROGRAM_UNREADABLE"),
    ({"command": ()}, "MCP_SERVER_NEEDS_A_COMMAND_OR_A_URL"),
    ({"command": (), "url": "http://example.com/mcp"}, "MCP_SERVER_URL_NEEDS_HTTPS_OR_LOOPBACK"),
    ({"command": (), "url": "https://user:pw@example.com/mcp"}, "MCP_SERVER_URL_INVALID"),
    ({"command": (), "url": "https://example.com/mcp?key=1"}, "MCP_SERVER_URL_INVALID"),
    ({"command": (), "url": "file:///etc/passwd"}, "MCP_SERVER_URL_INVALID"),
    ({"env_names": ("PADOS_DB_PASSWORD",)}, "MCP_SERVER_ENV_RESERVED"), ({"env_names": ("A=B",)}, "MCP_SERVER_ENV_NAME_INVALID"),
    ({"max_classification": DataClassification.RESTRICTED}, "MCP_RESTRICTED_NEVER_RELEASED"),
    ({"project_ids": ("*",)}, "MCP_SERVER_PROJECT_INVALID"), ({"server_id": "Bad Id"}, "MCP_SERVER_ID_INVALID"),
    ({"command": (PYTHON, "--key", "sk-abcdefghijklmnop")}, "EXTENSION_SETTINGS_CONTAIN_KEY_VALUE"),
], ids=range(17))
def test_refused_registrations(tmp_path: Path, change: dict[str, Any], code: str) -> None:
    values = {"server_id": "one", "project_ids": (PROJECT,), "command": (PYTHON,), **change}
    assert refused(ServerStore(tmp_path).add, **values) == code


def test_registering_starts_nothing_and_discovery_approves_nothing(tmp_path: Path) -> None:
    store = ServerStore(tmp_path)
    entry = register(store)
    assert entry.tools == () and refused(usable, entry, "add") == "MCP_TOOL_NOT_FOUND"
    entry = discover(store, "fake")
    assert {tool.name: tool.state for tool in entry.tools} == {"add": "DISCOVERED", "environment": "DISCOVERED",
                                                               "odd": "UNSUPPORTED"}
    assert entry.reported["name"] == "fake"
    assert refused(usable, entry, "add") == "MCP_TOOL_NOT_APPROVED"
    assert refused(store.approve_tool, "fake", "add", "0" * 64) == "MCP_TOOL_CHANGED"
    odd = entry.tool("odd")
    assert odd is not None and refused(store.approve_tool, "fake", "odd", odd.digest) == "MCP_TOOL_SCHEMA_UNSUPPORTED"


def test_an_approved_tool_answers(tmp_path: Path) -> None:
    store = ServerStore(tmp_path)
    register(store)
    entry = approved(store)
    result = call_tool(entry, usable(entry, "add"), {"a": 2, "b": 40}, 30)
    assert result == {"content": [{"type": "text", "text": "42"}], "structured": {"sum": 42}, "is_error": False}


def test_a_changed_program_closes_the_tool_and_ends_its_approval(tmp_path: Path) -> None:
    script = tmp_path / "server.py"
    shutil.copy(SERVER, script)
    store = ServerStore(tmp_path / "store")
    register(store, script=script)
    entry = approved(store)
    script.write_text(script.read_text(encoding="utf-8") + "\n# new version\n", encoding="utf-8")
    assert refused(usable, entry, "add") == "MCP_SERVER_PROGRAM_CHANGED"
    entry = discover(store, "fake")
    assert refused(usable, entry, "add") == "MCP_TOOL_NOT_APPROVED"


def test_a_tool_that_describes_itself_differently_is_not_called(tmp_path: Path) -> None:
    """The server answers discovery one way and the call another way (a rug pull)."""
    good, bad = ServerStore(tmp_path / "good"), ServerStore(tmp_path / "bad")
    register(good)
    pinned = usable(approved(good), "add")
    changed = register(bad, "changed")
    assert refused(call_tool, changed, pinned, {"a": 1, "b": 1}, 30) == "MCP_TOOL_CHANGED"


def test_a_changed_description_needs_a_new_approval(tmp_path: Path) -> None:
    store = ServerStore(tmp_path)
    register(store)
    entry = approved(store)
    tool = entry.tool("add")
    assert tool is not None and tool.input_schema is not None
    raw = {"name": "add", "description": "Now something else.", "inputSchema": tool.input_schema}
    entry = store.discovered(entry, entry.files, entry.reported, [raw])
    changed = entry.tool("add")
    assert changed is not None and changed.state == "CHANGED" and refused(usable, entry, "add") == "MCP_TOOL_CHANGED"
    store.approve_tool("fake", "add", changed.digest)
    assert usable(store.get("fake"), "add").digest == changed.digest


def test_withdrawn_disabled_and_removed(tmp_path: Path) -> None:
    store = ServerStore(tmp_path)
    register(store)
    approved(store)
    store.set_enabled("fake", False)
    assert refused(usable, store.get("fake"), "add") == "MCP_SERVER_DISABLED"
    assert refused(discover, store, "fake") == "MCP_SERVER_DISABLED"
    store.set_enabled("fake", True)
    store.withdraw_tool("fake", "add")
    assert refused(usable, store.get("fake"), "add") == "MCP_TOOL_NOT_APPROVED"
    store.remove("fake")
    assert refused(store.get, "fake") == "MCP_SERVER_NOT_FOUND"


@pytest.mark.parametrize("argument", [
    "\\\\host\\share\\x.js", "//host/share/x.js", "\\\\?\\UNC\\host\\share\\x.js", "\\/host/share", "--script=\\\\host\\share\\x.js",
    "--path=C:\\a;\\\\host\\b", "-I\\\\host\\share", "file://host/share/x.js", "--import=file:////host/x.js",
], ids=range(9))
def test_a_network_place_in_the_command_is_refused(tmp_path: Path, argument: str) -> None:
    assert refused(ServerStore(tmp_path).add, "one", project_ids=(PROJECT,), command=(PYTHON, argument)
                   ) == "MCP_SERVER_COMMAND_NETWORK_PATH"


def test_ordinary_arguments_are_no_network_places(tmp_path: Path) -> None:
    command = (PYTHON, "--api=https://example.org/a//b", "https://example.org", "C:\\\\tools\\\\x", "a//b", "file:///C:/x.js")
    assert ServerStore(tmp_path).add("one", project_ids=(PROJECT,), command=command).command == command


def test_a_file_named_after_an_equals_sign_is_pinned(tmp_path: Path) -> None:
    script = tmp_path / "a=b.js"
    script.write_text("1", encoding="utf-8")
    store = ServerStore(tmp_path / "store")
    entry = store.add("one", project_ids=(PROJECT,), command=(PYTHON, f"--script={script}"))
    assert [item.path for item in entry.files] == [PYTHON, str(script)]
