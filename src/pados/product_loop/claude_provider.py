# SPDX-License-Identifier: AGPL-3.0-only
"""Claude Code adapter: the Codex adapter's governed procedure with Claude Code's command line.

Scope, classification, secret and output checks are inherited unchanged. Claude Code runs without any tool that
executes commands or reaches the network, without the user's own settings, hooks, skills and MCP servers, and without
saving a session. It signs in with the account already set up on this machine; no API key is passed on. It is used
only when the operator selects it (``PADOS_PRODUCT_LOOP_PROVIDER=CLAUDE_CODE``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Final

from pados.operability.host_program import find_program
from pados.product_loop.codex_provider import CodexCliMaker
from pados.worker.schemas import WorkerType

# No Bash, PowerShell or web tool; the file tools stay inside the working directory (--restricted).
CONFINEMENT: Final = ("--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
                      "--permission-prompts", "none")


class ClaudeCodeMaker(CodexCliMaker):
    worker_type = WorkerType.CLAUDE_CODE
    provider_id = "PADOS_CLAUDE_CODE"
    label = "Claude Code"
    code = "CLAUDE"
    runtime_name = "claude-code"

    @staticmethod
    def _find_executable() -> str | None:
        return find_program("claude")

    def _argv(self, workspace: Path) -> list[str]:
        executable = self.executable_resolver()
        if executable is None:
            raise PermissionError("CLAUDE_EXECUTABLE_UNAVAILABLE")
        return [executable, "--print", "--output-format", "json", *CONFINEMENT, "--tools", "Read,Edit,Write",
                "--permission-mode", "acceptEdits"]
