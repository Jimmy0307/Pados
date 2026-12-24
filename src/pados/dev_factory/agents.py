# SPDX-License-Identifier: AGPL-3.0-only
"""Codex and Claude Code as pure question-and-answer models: they get no tools at all.

An agent cannot open a file, run a command or reach a repository, because it has nothing to do that with. It asks for
files in its answer and the factory supplies them from the tree under work (``conversation.py``). The command line
turns the tools off; ``inspect_codex`` and the start event of Claude Code prove that they are off, and any answer
during which a tool was used is thrown away.

Both use the sign-in already on this computer. They start in an empty directory with a fixed list of environment
variables, and their process tree is bounded and ends with the call.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pados.dev_factory.plan import Agent, FactoryError
from pados.dev_factory.process import bounded, trusted_program
from pados.operability.host_program import host_environment
from pados.product_loop.codex_provider import CodexCliMaker, windows_sandbox

MAX_ANSWER = 1_000_000
_CODEX_OFF = ("shell_tool", "unified_exec", "unified_exec_tty", "code_mode_host", "apps", "browser_use", "browser_use_external",
              "computer_use", "goals", "hooks", "image_generation", "in_app_browser", "memories", "multi_agent", "plugins",
              "remote_plugin", "skill_search", "sleep_tool", "tool_suggest", "view_image", "worktrees", "shell_snapshot",
              "workspace_dependencies")
# What Codex still offers with everything off. None of it reads a file or starts a program; apply_patch cannot write in
# the read-only sandbox, and the resource tools have no server to ask.
_CODEX_HARMLESS = frozenset({"exec", "wait", "request_user_input", "request_user_input_async", "send_message_to_user_async",
                             "followup_task", "interrupt_agent", "list_agents", "send_message", "spawn_agent", "wait_agent",
                             "apply_patch", "clock__curr_time", "list_mcp_resource_templates", "list_mcp_resources",
                             "read_mcp_resource", "update_plan"})
UNNAMED_TOOLS = "exec without a list of its tools"
# How Codex explains calling any tool, offered or not. Only these exact words are passed over; other wording is refused.
_CODEX_EXAMPLES = ("All nested tools are available on the global `tools` object, for example `await tools.exec_command(...)`.",
                   "Tool names are exposed as normalized JavaScript identifiers, for example `await tools.mcp__ologs__get_profile(...)`.")
_CODEX_SPEECH = frozenset({"agent_message", "reasoning", "error"})
_CLAUDE = ("--print", "--output-format", "stream-json", "--verbose", "--restricted", "--safe-mode", "--strict-mcp-config",
           "--no-session-persistence", "--permission-prompts", "none", "--permission-mode", "dontAsk", "--tools", "")


@dataclass(frozen=True)
class AgentResult:
    ok: bool
    answer: str
    failure: str | None = None


def _executable(agent: Agent, project: Sequence[Path] = ()) -> str:
    """Never one that lies in ``project``: what a person approved names the programs, and those are none of the project's."""
    return trusted_program("codex" if agent == "CODEX" else "claude", project)


def _argv(agent: Agent, empty: Path, project: Sequence[Path] = ()) -> list[str]:
    if agent == "CLAUDE_CODE":
        return [_executable(agent, project), *_CLAUDE]
    disabled = [part for feature in _CODEX_OFF for part in ("--disable", feature)]
    return [_executable(agent, project), "exec", "--sandbox", "read-only", *windows_sandbox(), "--ephemeral", "--ignore-user-config",
            "--skip-git-repo-check", *disabled, "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0", "--json",
            "--cd", str(empty), "-"]


def _events(output: bytes) -> Iterator[dict[str, Any]]:
    for line in output.decode("utf-8", "replace").splitlines():
        if line.startswith("{"):
            event = json.loads(line)
            if isinstance(event, dict):
                yield event


def _codex_acts(output: bytes) -> bool:
    """Whether the output so far shows anything but speech. An unfinished last line is read again next time."""
    try:
        items = [event["item"] for event in _events(output[:output.rfind(b"\n") + 1])
                 if event.get("type") in ("item.started", "item.completed")]
        return any(item.get("type") not in _CODEX_SPEECH for item in items)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False  # judged when the answer is read


def _codex_answer(output: bytes) -> str:
    items = [event["item"] for event in _events(output) if event.get("type") in ("item.started", "item.completed")]
    if any(item.get("type") not in _CODEX_SPEECH for item in items):
        raise PermissionError("AGENT_USED_A_TOOL")
    return str([item["text"] for item in items if item["type"] == "agent_message"][-1])


def _claude_answer(output: bytes) -> str:
    events = list(_events(output))
    start = next(event for event in events if event.get("type") == "system" and event.get("subtype") == "init")
    if start["tools"] or start["mcp_servers"]:
        raise PermissionError("AGENT_HAS_TOOLS")
    for event in events:
        content = event.get("message", {}).get("content", []) if event.get("type") == "assistant" else []
        if any(isinstance(part, dict) and "tool" in str(part.get("type")) for part in content):
            raise PermissionError("AGENT_USED_A_TOOL")
    result = next(event for event in reversed(events) if event.get("type") == "result")
    if result["is_error"]:
        raise ValueError("AGENT_REPORTED_ERROR")
    return str(result["result"])


def call(agent: Agent, prompt: str, *, timeout: int, project: Sequence[Path] = ()) -> AgentResult:
    """``project``: the folders whose content the project controls. No program is taken from there."""
    with tempfile.TemporaryDirectory(prefix="pados-agent-", ignore_cleanup_errors=True) as directory:
        empty = Path(directory) / "empty"
        empty.mkdir()
        done = bounded(_argv(agent, empty, project), cwd=empty, env=CodexCliMaker._environment(project), data=prompt.encode("utf-8"),
                       timeout=timeout, logs=Path(directory), end_when=_codex_acts if agent == "CODEX" else None)
    if done.stopped == "ENDED_BY_CALLER":  # it did something: end the run, do not retry
        raise FactoryError("AGENT_USED_A_TOOL")
    if done.stopped or done.exit_code != 0:
        return AgentResult(False, "", "AGENT_TIMEOUT" if done.stopped else "AGENT_FAILED")
    try:
        answer = (_codex_answer if agent == "CODEX" else _claude_answer)(done.output)
    except PermissionError as exc:
        raise FactoryError(str(exc)) from None  # the boundary did not hold: stop the run, do not retry
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, StopIteration, RecursionError):
        return AgentResult(False, "", "AGENT_ANSWER_UNREADABLE")
    return AgentResult(True, answer) if len(answer) <= MAX_ANSWER else AgentResult(False, "", "AGENT_ANSWER_TOO_LARGE")


# -- proof that Codex offers no tool that reads or runs anything ---------------------------------------------------------
class _Recorder(BaseHTTPRequestHandler):
    requests: list[bytes]

    def do_POST(self) -> None:
        self.requests.append(self.rfile.read(int(self.headers.get("content-length", 0))))
        self.send_response(400)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        """Silent."""


def _nested(description: str) -> set[str]:
    """The tools ``exec`` can call. One that is declared without the usual heading counts too, and an ``exec`` that names
    none has a form this code does not know: what it can do is then unknown, not harmless."""
    named = set(re.findall(r"(?m)^#+ `([\w.]+)`", description))
    for example in _CODEX_EXAMPLES:
        description = description.replace(example, "", 1)
    called = set(re.findall(r"\btools\.(\w+)\s*\(", description)) | set(re.findall(r"\bdeclare (?:async )?function (\w+)", description))
    return named | called if named else {UNNAMED_TOOLS}


def offered_tools(request: dict[str, Any]) -> set[str]:
    """Every tool name in a Codex model request, including those only described inside its ``exec`` tool."""
    names: set[str] = set()

    def visit(tools: list[dict[str, Any]]) -> None:
        for tool in tools:
            if tool.get("type") == "namespace":
                visit(tool.get("tools", []))
                continue
            names.add(str(tool.get("name") or tool.get("type")))
            if tool.get("name") == "exec":
                names.update(_nested(str(tool.get("description"))))

    visit(request.get("tools", []))
    for item in request.get("input", []):
        if isinstance(item, dict) and item.get("type") == "additional_tools":
            visit(item.get("tools", []))
    return names


def inspect_codex(project: Sequence[Path] = ()) -> None:
    """Let Codex send one request to a recorder on this computer (no model, no sign-in) and read its tool list."""
    seen: list[bytes] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Recorder", (_Recorder,), {"requests": seen}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    provider = (f'model_providers.recorder={{name="recorder",base_url="http://127.0.0.1:{server.server_port}/v1",'
                'wire_api="responses",request_max_retries=0,stream_max_retries=0}')
    try:
        with tempfile.TemporaryDirectory(prefix="pados-agent-", ignore_cleanup_errors=True) as directory:
            empty = Path(directory) / "empty"
            empty.mkdir()
            argv = _argv("CODEX", empty, project)
            bounded([*argv[:-1], "-c", 'model_provider="recorder"', "-c", provider, "-"], cwd=empty,
                    env=CodexCliMaker._environment(project), data=b"hello", timeout=60, logs=Path(directory))
    finally:
        server.shutdown()
        server.server_close()
    try:
        offered = offered_tools(json.loads(seen[0]))
    except (IndexError, ValueError):
        raise FactoryError("CODEX_TOOLS_NOT_INSPECTED") from None
    if not offered or offered - _CODEX_HARMLESS:
        raise FactoryError("CODEX_OFFERS_TOOLS")


def installed(agent: Agent, project: Sequence[Path] = ()) -> str:
    """The version, for the run's evidence."""
    program = _executable(agent, project)
    done = subprocess.run([program, "--version"], capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=False,
                          cwd=Path(program).parent, env=host_environment(os.environ, project), stdin=subprocess.DEVNULL)
    return done.stdout.strip()[:100]
