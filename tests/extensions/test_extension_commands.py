"""The commands: what a person sees, that only a person gives access, and that no output carries a token."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import pados.extensions.terminal as terminal
import pados.external_runtimes.cli as external_cli
import pados.mcp_gateway.cli as gateway_cli
import pados.mcp_server.cli as server_cli
import pados.skills.cli as skills_cli
from pados.cli.main import app
from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.identity import person
from pados.mcp_server.clients import ClientStore
from pados.mcp_server.data import ProjectFacts

PROJECT = "11111111-1111-4111-8111-111111111111"
SERVERS = Path(__file__).resolve().parents[1] / "mcp_gateway" / "servers"
PYTHON = getattr(sys, "_base_executable", None) or sys.executable
CLI = CliRunner()


def _as_asked(prompt: str) -> str:
    return prompt.removeprefix("Type ").split(" to ")[0] + "\n"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def known(project_ids: tuple[str, ...]) -> list[ProjectFacts]:
        if any(item != PROJECT for item in project_ids):
            raise ExtensionError("MCP_PROJECT_NOT_FOUND")
        return [ProjectFacts(PROJECT, "Mine", "ACTIVE", DataClassification.PUBLIC)] if project_ids else []

    for module in (server_cli, gateway_cli, skills_cli, external_cli):
        monkeypatch.setattr(module, "known_projects", known)
        monkeypatch.setattr(module, "extensions_dir", lambda: tmp_path / "ext")
    monkeypatch.setattr(terminal, "record_owner_event", lambda *_: True)
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", _as_asked)
    monkeypatch.setattr(person, "_account", lambda: "someone")
    return tmp_path


def run(*arguments: str, code: int = 0) -> str:
    done = CLI.invoke(app, list(arguments))
    assert done.exit_code == code, done.output
    return done.output


def test_a_client_is_added_listed_and_revoked(home: Path) -> None:
    file = home / "token"
    out = run("mcp", "client", "add", "claude-code", "--project", PROJECT, "--token-file", str(file), "--allow-drafts")
    token = file.read_text(encoding="ascii").strip()
    assert token not in out and "readable" in out
    listed = run("mcp", "client", "list", "--json")
    [client] = json.loads(listed)["clients"]
    assert client["state"] == "ACTIVE" and "drafts:write" in client["scopes"] and "sha256" not in listed
    assert "claude-code ACTIVE" in run("mcp", "client", "list")
    run("mcp", "client", "revoke", "claude-code")
    with pytest.raises(ExtensionError, match="MCP_CLIENT_REVOKED"):
        ClientStore(home / "ext").authenticate(token)


def test_a_script_can_give_no_access(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(person, "_at_terminal", lambda: False)
    skill = home / "s.md"
    skill.write_text("---\nname: s\nversion: 1.0.0\npurpose: p\nlicence: MIT\nsource: own\n---\nText.\n", encoding="utf-8")
    run("skill", "add", str(skill))
    for arguments in (("mcp", "client", "add", "x", "--project", PROJECT), ("skill", "enable", "s", "--project", PROJECT),
                      ("mcp", "server", "add", "x", "--project", PROJECT, "--", PYTHON),
                      ("external", "set-rea", "--project", PROJECT, "--", PYTHON),
                      ("external", "set-openmaic", "--project", PROJECT, "--endpoint", "http://127.0.0.1:3000")):
        assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in run(*arguments, code=1)
    assert "No MCP clients." in run("mcp", "client", "list") and "No MCP servers." in run("mcp", "server", "list")


def test_a_server_from_registration_to_an_approved_tool(home: Path) -> None:
    run("mcp", "server", "add", "local", "--project", PROJECT, "--", PYTHON, "-B", str(SERVERS / "fake_mcp_server.py"))
    assert "add DISCOVERED" in run("mcp", "server", "discover", "local")
    shown = run("mcp", "tool", "approve", "local", "add")
    assert "Add two numbers." in shown and "not checked" in shown and "approved add" in shown
    assert "add AUTHORISED" in run("mcp", "server", "list")
    [server] = json.loads(run("mcp", "server", "list", "--json"))["servers"]
    assert server["tools"][0]["validated"] is False
    assert "MCP_TOOL_SCHEMA_UNSUPPORTED" in run("mcp", "tool", "approve", "local", "odd", code=1)
    run("mcp", "tool", "withdraw", "local", "add")
    run("mcp", "server", "disable", "local")
    assert "local disabled" in run("mcp", "server", "list")
    run("mcp", "server", "enable", "local")
    run("mcp", "server", "remove", "local")
    assert "MCP_SERVER_NOT_FOUND" in run("mcp", "tool", "show", "local", "add", code=1)


def test_a_strangers_text_cannot_steer_the_terminal() -> None:
    shown = terminal.printable_text("a\x1b[2J\u202eb\r\nc\u3000d")
    assert shown == "a\\x1b[2J\\u202eb\nc\u3000d"


def test_steps_need_one_source_of_arguments(home: Path) -> None:
    base = ("mcp", "step", "propose", "local", "add", "--project", PROJECT)
    assert "MCP_ARGUMENTS_NEED_ONE_SOURCE" in run(*base, code=1)
    for text in ("[1]", "{", "null"):
        assert "MCP_ARGUMENTS_INVALID" in run(*base, "--arguments", text, code=1)
    assert "No MCP steps." in run("mcp", "step", "list")
    assert "MCP_STEP_NOT_FOUND" in run("mcp", "step", "run", "mcpstep-x", code=1)


def test_a_skill_is_shown_before_it_is_enabled(home: Path) -> None:
    file = home / "s.md"
    file.write_text("---\nname: s\nversion: 1.0.0\npurpose: p\nlicence: MIT\nsource: own\n---\nWork slowly.\n", encoding="utf-8")
    run("skill", "add", str(file))
    assert "enabled nowhere" in run("skill", "list")
    out = run("skill", "enable", "s", "--project", PROJECT)
    assert out.index("Work slowly.") < out.index("enabled s") and '"sha256"' in out
    assert json.loads(run("skill", "list", "--json"))["skills"][0]["projects"][0]["state"] == "ENABLED"
    run("skill", "disable", "s", "--project", PROJECT)
    run("skill", "remove", "s")
    assert "SKILL_NOT_FOUND" in run("skill", "show", "s", code=1)


def test_runtimes_are_labelled_and_switched(home: Path) -> None:
    assert run("external", "list").count("NOT_CONFIGURED NOT_LIVE_VALIDATED") == 2
    run("external", "set-rea", "--project", PROJECT, "--expected-version", "6.4.0", "--", PYTHON, "-B",
        str(SERVERS / "fake_rea.py"))
    health: dict[str, Any] = json.loads(run("external", "health", "rea"))
    assert health["status"] == "AVAILABLE" and health["evidence"] == "NOT_LIVE_VALIDATED"
    file = home / "app.bin"
    file.write_bytes(b"x")
    assert json.loads(run("external", "inspect", str(file), "--project", PROJECT).split("\n", 1)[1])["accepted_into_loop"]
    run("external", "disable", "rea")
    assert "RUNTIME_DISABLED" in run("external", "health", "rea", code=1)
    run("external", "enable", "rea")
    run("external", "remove", "rea")
    assert "RUNTIME_UNKNOWN" in run("external", "health", "other", code=1)


def test_a_script_cannot_turn_anything_on_again_or_send_a_goal(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run("mcp", "server", "add", "local", "--project", PROJECT, "--", PYTHON)
    run("mcp", "server", "disable", "local")
    run("external", "set-openmaic", "--project", PROJECT, "--endpoint", "http://127.0.0.1:9")
    monkeypatch.setattr(external_cli.ExternalRuntimes, "learn", lambda *_: pytest.fail("the goal was sent"))
    monkeypatch.setattr(person, "_at_terminal", lambda: False)
    assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in run("external", "learn", "CAD", "--project", PROJECT, code=1)
    run("external", "disable", "openmaic")
    for arguments in (("mcp", "server", "enable", "local"), ("external", "enable", "openmaic")):
        assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in run(*arguments, code=1)
    assert "local disabled" in run("mcp", "server", "list") and "openmaic DISABLED" in run("external", "list")
