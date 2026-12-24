# SPDX-License-Identifier: AGPL-3.0-only
"""Every code a kind of work can refuse with has a sentence in both languages."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from pados.dev_factory.project_checks import sandboxed
from pados.packs.decisions import report

ROOT = Path(__file__).resolve().parents[2]
PACKS = ROOT / "src" / "pados" / "packs"
SOURCES = [*(ROOT / "src" / "pados" / "work_kinds").glob("*.py"), *PACKS.glob("decisions/*.py"), *PACKS.glob("statistics/*.py"), *PACKS.glob("drawings/*.py"), *PACKS.glob("language_servers/*.py"),
           *PACKS.glob("extraction/*.py"), *PACKS.glob("problem_solving/*.py"), PACKS / "files" / "work_kinds.py", PACKS / "files" / "blocks.py",
           PACKS / "files" / "python_outline.py", *(ROOT / "src" / "pados" / "dev_factory" / "project_checks").glob("*.py")]
# The page offers only installed kinds that have a tool, and commands are registered at the terminal.
NEVER_SHOWN = {"WORK_KIND_UNKNOWN", "WORK_KIND_HAS_NO_TOOL", "PROJECT_CHECK_ARGUMENT_INVALID", "PROJECT_CHECKS_TOO_MANY"}


def refused_codes() -> set[str]:
    codes = set(report._REFUSALS.values()) | {"ALGORITHM_INPUT_NOT_ACCEPTED", "PROJECT_CHECKS_NONE", "LANGUAGE_SERVERS_NONE"}
    codes |= {sandboxed.NO_SANDBOX, sandboxed.NEEDS_GIT, sandboxed.FILES, sandboxed.PROGRAM, sandboxed.BUSY, sandboxed.LEFTOVER}
    for path in [*SOURCES, ROOT / "src" / "pados" / "work_management" / "outputs.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"ToolRefused", "InputRefused", "CheckError", "WorkRefused"}
                    and node.args and isinstance(node.args[0], ast.Constant)):
                codes.add(str(node.args[0].value))
    return codes - NEVER_SHOWN


def test_every_refusal_has_two_messages() -> None:
    catalogue = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "web" / "src" / "i18n").glob("*.ts"))
    count = {code: len(re.findall(rf'"error\.{code}":', catalogue)) for code in refused_codes()}
    assert len(count) > 40 and {code for code, found in count.items() if found != 2} == set()
