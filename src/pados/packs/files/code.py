# SPDX-License-Identifier: AGPL-3.0-only
"""Facts about code, read without running it: symbols of a Python file, and what a Git diff changes."""
from __future__ import annotations

import ast
import re
import warnings
from typing import Any

from pados.packs.files.errors import ReadError

MAX_SOURCE_BYTES = 2 * 1024 * 1024
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_ESCAPE = re.compile(rb'\\([0-7]{3}|[abfnrtv"\\])')
_SIMPLE = {b"a": b"\a", b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v", b'"': b'"', b"\\": b"\\"}


def _name(node: ast.expr) -> str | None:
    """``a.b.c`` for a plain dotted name, else None (the target is computed)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = _name(node.value)
        return f"{left}.{node.attr}" if left else None
    return None


class _Symbols(ast.NodeVisitor):
    def __init__(self) -> None:
        self.scope: tuple[str, ...] = ()
        self.symbols: list[dict[str, Any]] = []
        self.imports: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []

    def _define(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, kind: str) -> None:
        outer, self.scope = self.scope, (*self.scope, node.name)
        self.symbols.append({"name": ".".join(self.scope), "kind": kind, "line": node.lineno, "end_line": node.end_lineno,
                             "documented": ast.get_docstring(node) is not None})
        self.generic_visit(node)
        self.scope = outer

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._define(node, "class")

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._define(node, "function")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._define(node, "async function")

    def visit_Import(self, node: ast.Import) -> None:
        self.imports.extend({"module": item.name, "name": None, "line": node.lineno} for item in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        self.imports.extend({"module": module, "name": item.name, "line": node.lineno} for item in node.names)

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append({"target": _name(node.func), "in": ".".join(self.scope), "line": node.lineno})
        self.generic_visit(node)


def read_python(data: bytes, _media_type: str) -> dict[str, Any]:
    if len(data) > MAX_SOURCE_BYTES:
        raise ReadError("FILES_INPUT_TOO_LARGE")
    visitor = _Symbols()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # the file's own invalid escapes are not this program's warnings
            visitor.visit(ast.parse(data))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ReadError("CODE_NOT_PARSEABLE") from None
    return {"language": "python", "symbols": visitor.symbols, "imports": visitor.imports, "calls": visitor.calls,
            "notes": ["names are as written; imports, aliases and dynamic calls are not resolved"]}


def _path(raw: str) -> str | None:
    """A path from a diff header: Git quotes unusual names C-style; ``/dev/null`` means no file."""
    raw = raw.rstrip("\t")  # Git ends a name that contains a space with a tab
    if raw.startswith('"') and raw.endswith('"') and len(raw) > 1:
        body = raw[1:-1].encode("utf-8", "surrogateescape")
        raw = _ESCAPE.sub(lambda m: _SIMPLE[m[1]] if m[1] in _SIMPLE else bytes([int(m[1], 8) & 255]), body).decode("utf-8", "replace")
    return None if raw == "/dev/null" else raw.removeprefix("a/").removeprefix("b/") if raw[:2] in ("a/", "b/") else raw


def _same_name(header: str) -> str:
    """The path in ``diff --git a/X b/X``. Differing names always come with rename or ---/+++ lines."""
    rest = header.removeprefix("diff --git ")
    middle = len(rest) // 2
    return _path(rest[:middle]) or "" if len(rest) % 2 and rest[middle] == " " else ""


def _header(entry: dict[str, Any], line: str) -> None:
    for prefix, key in (("rename from ", "old_path"), ("rename to ", "path"), ("copy from ", "old_path"), ("copy to ", "path")):
        if line.startswith(prefix):
            quoted = line.removeprefix(prefix)
            entry[key] = _path(quoted) if quoted.startswith('"') else quoted
            entry["change"] = "renamed" if prefix.startswith("rename") else "copied"
    if line.startswith("new file mode"):
        entry["change"] = "added"
    elif line.startswith("deleted file mode"):
        entry["change"] = "deleted"
    elif line.startswith(("Binary files ", "GIT binary patch")):
        entry["binary"] = True
    elif line.startswith("new mode "):
        entry["mode"] = line.removeprefix("new mode ")
    elif line.startswith("+++ ") and (path := _path(line[4:])) or line.startswith("--- ") and (path := _path(line[4:])):
        entry["path"] = path if line.startswith("+++ ") or not entry["path"] else entry["path"]


def read_diff(data: bytes, _media_type: str) -> dict[str, Any]:
    """Files, line counts and changed ranges of ``git diff`` output. Line counts follow the hunk headers, so changed
    text that looks like a header is never mistaken for one."""
    lines = data.decode("utf-8", "replace").split("\n")
    files: list[dict[str, Any]] = []
    old = new = 0
    for line in lines:
        if old > 0 or new > 0:
            entry, mark = files[-1], line[:1]
            if mark == "\\":
                continue
            if mark not in ("+", "-", " ", ""):
                raise ReadError("DIFF_MALFORMED")
            old, new = old - (mark != "+"), new - (mark != "-")
            entry["added"] += mark == "+"
            entry["removed"] += mark == "-"
            if old < 0 or new < 0:
                raise ReadError("DIFF_MALFORMED")
        elif line.startswith("diff --git "):
            files.append({"path": _same_name(line), "old_path": None, "change": "modified", "binary": False, "mode": None,
                          "added": 0, "removed": 0, "ranges": []})
        elif files and (found := _HUNK.match(line)):
            old, new = int(found[2] or 1), int(found[4] or 1)
            files[-1]["ranges"].append({"start": int(found[3]), "lines": new})
        elif files:
            _header(files[-1], line)
    if old or new or any(not item["path"] for item in files) or (not files and data.strip()):
        raise ReadError("DIFF_MALFORMED")
    return {"files": files, "added": sum(item["added"] for item in files), "removed": sum(item["removed"] for item in files)}
