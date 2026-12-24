# SPDX-License-Identifier: AGPL-3.0-only
"""``docs/architecture/UNREACHED_MODULES.md`` stays true: what it names exists and no product entry reaches it."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
DOCUMENT = ROOT / "docs" / "architecture" / "UNREACHED_MODULES.md"
# The last ones are started by name in another process or loaded by a file path, so no import leads to them.
ENTRIES = ("pados.cli.main", "pados.api.app", "pados.work_kinds.runner", "pados.install.__main__", "pados.remote.serve",
           "pados.packs.knowledge.provider", "pados.worker.probes.markdown_references", "pados.external_runtimes.rea_worker",
           "pados.packs.ocr._raster_worker")


def _modules() -> dict[str, Path]:
    named = {".".join(path.relative_to(SRC).with_suffix("").parts): path for path in (SRC / "pados").rglob("*.py")}
    return {name.removesuffix(".__init__"): path for name, path in named.items()}


def _named_in(node: ast.AST, package: list[str]) -> set[str]:
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    if isinstance(node, ast.ImportFrom):
        start = package[: len(package) - node.level + 1] if node.level else []
        base = ".".join([*start, *([node.module] if node.module else [])])
        return {base, *(f"{base}.{alias.name}" for alias in node.names)}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):  # ``python -m pados.x.y``
        return set(re.findall(r"^(pados(?:\.\w+)+)", node.value))
    return set()


def _imports(name: str, path: Path, modules: dict[str, Path]) -> set[str]:
    package = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
    found = {target for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))) for target in _named_in(node, package)}
    whole = {".".join(parts[:end]) for parts in (target.split(".") for target in found if target in modules)
             for end in range(1, len(parts) + 1)}
    return whole & set(modules)


def _reached(modules: dict[str, Path]) -> set[str]:
    todo = [*ENTRIES, *(name for name in modules if name.endswith(".work_kinds") or name.startswith("pados.release."))]
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(_imports(name, modules[name], modules))
    return seen


def test_every_listed_module_exists_and_is_still_not_reached() -> None:
    table = DOCUMENT.read_text(encoding="utf-8").split("## Not reached")[1].split("`pados.remote.serve` is not")[0]
    listed = {name for row in table.splitlines() if row.startswith("| `") for name in re.findall(r"`(pados\.[\w.]+)`", row.split("|")[1])}
    modules = _modules()
    assert len(listed) > 50 and listed <= set(modules)
    assert not listed & _reached(modules), "remove the row of a module that is connected now"


def test_the_listed_tests_exist() -> None:
    text = DOCUMENT.read_text(encoding="utf-8")
    missing = [name for name in re.findall(r"tests/[\w/]+(?:\.py)?", text) if not (ROOT / name).exists()]
    assert not missing
