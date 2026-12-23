# SPDX-License-Identifier: AGPL-3.0-only
"""The Claude Code adapter: every check of the Codex adapter, a confined command line, and explicit selection."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pados.product_loop.claude_provider import ClaudeCodeMaker
from pados.product_loop.schemas import RuntimeStatus
from pados.worker.schemas import WorkerSpec, WorkerType
from tests.unit.test_pados_codex_provider import PUBLIC_PROJECT, codex_worker, contract


def _worker() -> WorkerSpec:
    return codex_worker().model_copy(update={"worker_id": "claude-code-runtime", "worker_type": WorkerType.CLAUDE_CODE})


def _make(root: Path, *, preference: str = "CLAUDE_CODE", classification: Any = PUBLIC_PROJECT,
          writes: dict[str, str] | None = None) -> tuple[Any, list[tuple[list[str], dict[str, Any]]]]:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def runner(argv: list[str], **kwargs: Any) -> Any:
        calls.append((argv, kwargs))
        for name, body in (writes or {"result.py": "result = 42\n"}).items():
            Path(kwargs["cwd"], name).write_text(body, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    maker = ClaudeCodeMaker(root, settings=SimpleNamespace(product_loop_provider=preference), runner=runner,
                            worker_discovery=lambda _settings: {"claude-code-runtime": _worker(), "codex-cli": codex_worker()},
                            executable_resolver=lambda: "/usr/bin/claude", classification_source=classification)
    return asyncio.run(maker.make(contract(root), run_id="run-1", attempt=1)), calls


def test_claude_runs_confined_in_the_temporary_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-value")
    result, calls = _make(tmp_path)
    assert result.status is RuntimeStatus.COMPLETED and result.execution_receipt["provider_id"] == "PADOS_CLAUDE_CODE"
    argv, kwargs = calls[0]
    assert argv[argv.index("--tools") + 1] == "Read,Edit,Write"
    assert {"--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"} <= set(argv)
    assert "bypassPermissions" not in argv and not any("dangerously" in item for item in argv)
    assert "ANTHROPIC_API_KEY" not in kwargs["env"] and "secretref://" not in kwargs["input"]
    assert kwargs["cwd"] != tmp_path and kwargs["cwd"].is_relative_to(tmp_path)


def test_the_inherited_checks_refuse_with_this_adapters_codes(tmp_path: Path) -> None:
    result, calls = _make(tmp_path, classification=lambda _project: "confidential")
    assert result.status is RuntimeStatus.BLOCKED and calls == []
    result, _ = _make(tmp_path, writes={"result.py": "result = 42\n", "extra.py": "x = 1\n"})
    assert result.summary.startswith("CLAUDE_OUTPUT_PATH_SCOPE_MISMATCH") and not (tmp_path / "extra.py").exists()


def test_auto_keeps_using_codex_even_when_only_claude_is_built(tmp_path: Path) -> None:
    result, calls = _make(tmp_path, preference="AUTO")
    assert result.summary == "CLAUDE_PROVIDER_ADAPTER_UNAVAILABLE" and calls == []
