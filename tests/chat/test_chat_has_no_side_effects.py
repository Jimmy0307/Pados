# SPDX-License-Identifier: AGPL-3.0-only
"""AI Chat cannot act. Checked on the code itself: what it imports, what SQL it writes, what it sends to a model."""
from __future__ import annotations

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "pados" / "chat"
SOURCES = {path.name: path.read_text(encoding="utf-8") for path in PACKAGE.glob("*.py")}
ALLOWED = ("pados.project_knowledge.errors", "pados.chat", "pados.runtime_plane", "pados.compute_node.line_stream", "pados.config", "pados.logging_config",
           "pados.control.product_errors", "pados.control.project_documents", "pados.enterprise.classification",
           "pados.memory.security", "pados.enterprise.secrets", "pados.execution.context",  # credential detectors
           "pados.providers.execution_binding", "pados.providers.setup",
           "pados.pictures", "pados.file_response")


def _imports(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {item.name for item in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module} | {f"{node.module}.{item.name}" for item in node.names if node.module == "pados.control"}
    return {name for name in found if name.startswith("pados") and name != "pados.control"}


def test_it_imports_no_work_approval_memory_or_process_code() -> None:
    for name, source in SOURCES.items():
        unknown = {item for item in _imports(source) if not item.startswith(ALLOWED)}
        assert not unknown, (name, unknown)
        assert not re.search(r"\b(subprocess|importlib|eval|exec|os\.system)\b", source), name


def test_it_uses_only_the_reading_half_of_the_document_module() -> None:
    used = set(re.findall(r"project_documents\.(\w+)", SOURCES["context.py"]))
    assert used == {"resolve_project_root", "list_documents", "read_document", "ProjectRoot"}


def test_it_writes_only_its_own_tables() -> None:
    written = {table for source in SOURCES.values()
               for table in re.findall(r"(?:INSERT INTO|UPDATE|DELETE FROM)\s+([a-z_]+)", source)}
    assert written == {"chat_conversations", "chat_messages", "chat_pictures"}


def test_no_tool_is_offered_to_a_model() -> None:
    calls = (PACKAGE.parent / "runtime_plane" / "calls.py").read_text(encoding="utf-8")
    assert "tools" not in calls and all("tools=" not in source for source in SOURCES.values())
