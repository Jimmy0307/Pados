# SPDX-License-Identifier: AGPL-3.0-only
"""The simulated sandbox isolates nothing: its results must say so, and no product code may rely on it."""
from __future__ import annotations

import ast
from pathlib import Path

from pados.sandbox.adapter import SimulatedSandboxAdapter
from pados.sandbox.policy import DataEgressPolicy, SandboxRequest

SOURCE = Path(__file__).resolve().parents[2] / "src" / "pados"


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return found


def test_no_product_code_uses_the_simulated_sandbox() -> None:
    users = [path.relative_to(SOURCE).as_posix() for path in SOURCE.rglob("*.py")
             if path.parent != SOURCE / "sandbox" and any(
                 name == "pados.sandbox" or name.startswith("pados.sandbox.") for name in _imports(path))]
    assert users == []


def test_a_simulated_run_never_claims_to_be_isolated(tmp_path: Path) -> None:
    run = SimulatedSandboxAdapter(lambda staged: {"out.txt": b"done"}, base_dir=tmp_path).run(
        SandboxRequest(), {"in.txt": b"x"}, DataEgressPolicy())
    record = run.to_dict()
    assert run.failure is None
    assert record["isolation"] == "VM_SANDBOX"  # what was asked for
    assert (record["adapter_kind"], record["enforced"]) == ("SIMULATED_DETERMINISTIC", False)  # what really happened
