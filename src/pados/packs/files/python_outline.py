# SPDX-License-Identifier: AGPL-3.0-only
"""What the Python files of the project folder define and import, read without running or importing them.

The step runs with the project folder as its working directory. Links are never followed, and nothing outside the folder
is opened.
"""
from __future__ import annotations

import os
import stat
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from pados.packs.files.code import MAX_SOURCE_BYTES, read_python
from pados.packs.files.errors import ReadError
from pados.packs.files.plain_file import plain_bytes
from pados.work_kinds.contract import Outcome, ToolInput, ToolRefused, ToolResult
from pados.work_kinds.writing import csv_file, markdown_table, plain

SKIP_DIRS = frozenset({"node_modules", "__pycache__", "venv", "env", "site-packages", "build", "dist"})
FILES_MAX, BYTES_MAX, SYMBOLS_MAX, PLACES_MAX = 2000, 40 * 1024 * 1024, 50_000, 50
_REPARSE_POINT = 0x400  # Windows: a junction is no symbolic link, but leads elsewhere all the same


@dataclass(frozen=True)
class Outline:
    path: str
    symbols: tuple[Mapping[str, Any], ...] = ()
    imports: tuple[str, ...] = ()
    problem: str | None = None


def places(raw: str) -> tuple[str, ...]:
    """The folders or files to read, relative to the project. Nothing typed means the whole project."""
    found: list[str] = []
    for line in filter(None, (item.strip() for item in raw.splitlines())):
        path = PurePosixPath(line.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or ":" in line:
            raise ToolRefused("PROJECT_PATH_INVALID", line[:80])
        found.append(path.as_posix())
    if len(found) > PLACES_MAX:
        raise ToolRefused("PROJECT_PATH_INVALID", str(PLACES_MAX))
    return tuple(dict.fromkeys(found)) or (".",)


def _is_link(path: Path) -> bool:
    facts = os.lstat(path)
    return stat.S_ISLNK(facts.st_mode) or bool(getattr(facts, "st_file_attributes", 0) & _REPARSE_POINT)


def _files_below(folder: Path) -> Iterator[Path]:
    for here, names, files in os.walk(folder):
        names[:] = sorted(name for name in names if name not in SKIP_DIRS and not name.startswith(".")
                          and not _is_link(Path(here) / name))
        yield from (Path(here) / name for name in sorted(files) if name.endswith((".py", ".pyi")))


def python_files(root: Path, chosen: Sequence[str]) -> list[Path]:
    found: dict[Path, None] = {}
    for place in chosen:
        start = root / place
        try:
            linked = any(_is_link(root.joinpath(*PurePosixPath(place).parts[:depth]))
                         for depth in range(1, len(PurePosixPath(place).parts) + 1))
        except OSError:
            raise ToolRefused("PROJECT_PATH_NOT_FOUND", place) from None
        if linked:
            raise ToolRefused("PROJECT_PATH_INVALID", place)
        for path in _files_below(start) if start.is_dir() else (start,):
            found[path] = None
            if len(found) > FILES_MAX:
                raise ToolRefused("PYTHON_FILES_TOO_MANY", str(FILES_MAX))
    if not found:
        raise ToolRefused("PYTHON_FILES_NOT_FOUND")
    return list(found)


def _outline(root: Path, path: Path) -> tuple[Outline, int]:
    name = path.relative_to(root).as_posix()
    try:
        if _is_link(path):
            raise ReadError("FILE_IS_A_LINK")
        data = plain_bytes(root, path, MAX_SOURCE_BYTES)
        facts = read_python(data, "text/x-python")
    except (ReadError, OSError) as exc:
        return Outline(name, problem=getattr(exc, "code", "FILE_NOT_READABLE")), 0
    modules = dict.fromkeys(str(item["module"]) for item in facts["imports"])
    return Outline(name, tuple(facts["symbols"]), tuple(modules)), len(data)


def outlines(root: Path, paths: Sequence[Path]) -> list[Outline]:
    found, size, symbols = [], 0, 0
    for path in paths:
        outline, read = _outline(root, path)
        size, symbols = size + read, symbols + len(outline.symbols)
        if size > BYTES_MAX or symbols > SYMBOLS_MAX:
            raise ToolRefused("PYTHON_FILES_TOO_MANY", f"{BYTES_MAX // 1024**2} MiB / {SYMBOLS_MAX}")
        found.append(outline)
    return found


_WORDS = {
    "zh": {"files": "檔案", "symbols": "定義", "unread": "無法讀取的檔案", "imports": "匯入", "nothing": "沒有定義類別或函式。",
           "head": ("名稱", "種類", "行", "有說明文字"), "yes": "有", "no": "無", "reason": "原因",
           "second_name": "這個檔案有第二個名稱（硬連結），可能是專案外的檔案，所以沒有讀取。若屬於專案，請用它的複本取代。",
           "limits": "只讀取檔案內容，沒有執行或匯入任何程式。名稱照原始碼所寫；動態產生的名稱與匯入別名不會解析。"},
    "en": {"files": "Files", "symbols": "Definitions", "unread": "Files that could not be read", "imports": "Imports",
           "nothing": "Defines no class or function.", "head": ("Name", "Kind", "Lines", "Documented"), "yes": "yes", "no": "no",
           "reason": "Reason",
           "second_name": "This file has a second name (a hard link), so it can be a file from outside the project and was not "
                          "read. If it belongs here, replace it with a copy of itself.",
           "limits": "The files were only read; nothing was run or imported. Names are as written: names made while a program "
                     "runs, and aliases of imports, are not resolved."},
}


def _report(title: str, found: Sequence[Outline], language: str) -> bytes:
    words: Any = _WORDS[language]
    unread = [item for item in found if item.problem]
    lines = [f"# {plain(title)}", "", str(words["limits"]), "",
             f"- {words['files']}: {len(found)}", f"- {words['symbols']}: {sum(len(item.symbols) for item in found)}",
             f"- {words['unread']}: {len(unread)}", ""]
    if unread:
        lines += [f"## {words['unread']}", "", *markdown_table((words["files"], words["reason"]), [
            (i.path, words["second_name"] if i.problem == "FILE_HAS_A_SECOND_NAME" else i.problem) for i in unread])]
    for item in found:
        if item.problem:
            continue
        lines += [f"## {plain(item.path)}", ""]
        if item.imports:
            lines += [f"{words['imports']}: " + ", ".join(plain(name) for name in item.imports), ""]
        lines += markdown_table(words["head"], [
            (row["name"], row["kind"], f"{row['line']}-{row['end_line']}", words["yes" if row["documented"] else "no"])
            for row in item.symbols]) if item.symbols else [str(words["nothing"]), ""]
    return "\n".join(lines).encode()


def _table(found: Sequence[Outline]) -> bytes:
    return csv_file([("path", "name", "kind", "line", "end_line", "documented"),
                     *((item.path, row["name"], row["kind"], row["line"], row["end_line"], row["documented"])
                       for item in found for row in item.symbols)])


def outline_project(given: ToolInput) -> ToolResult:
    root = Path.cwd()
    found = outlines(root, python_files(root, places(str(given.values.get("paths") or ""))))
    unread = sum(item.problem is not None for item in found)
    if unread == len(found):
        raise ToolRefused("PYTHON_FILES_NOT_READABLE")
    return ToolResult(Outcome.PARTIAL if unread else Outcome.COMPLETE,
                      {"python-symbols.md": _report(given.title, found, str(given.values["language"])),
                       "python-symbols.csv": _table(found)},
                      {"files_read": len(found) - unread, "files_not_read": unread,
                       "symbols": sum(len(item.symbols) for item in found)})
