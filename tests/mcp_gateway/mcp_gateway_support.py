from __future__ import annotations

import sys
from pathlib import Path

from pados.enterprise.classification import DataClassification
from pados.mcp_gateway.model import McpServerEntry
from pados.mcp_gateway.registry import ServerStore

PROJECT = "11111111-1111-4111-8111-111111111111"
SERVER = Path(__file__).parent / "servers" / "fake_mcp_server.py"
PYTHON = getattr(sys, "_base_executable", None) or sys.executable


def register(store: ServerStore, mode: str = "good", *, env_names: tuple[str, ...] = (),
             level: DataClassification = DataClassification.INTERNAL, script: Path = SERVER) -> McpServerEntry:
    return store.add("fake", project_ids=(PROJECT,), command=(PYTHON, "-B", str(script), mode), env_names=env_names,
                     max_classification=level)
