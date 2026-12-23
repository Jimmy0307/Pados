# SPDX-License-Identifier: AGPL-3.0-only
"""Safe output text for tools: a person's words can not become markup in a report or a formula in a spreadsheet."""
from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pados.work_kinds.contract import Choice, FieldKind, InputField, Label

LANGUAGE = InputField("language", FieldKind.CHOICE, Label("報告語言", "Language of the report"), 1, choices=(
    Choice("zh", Label("繁體中文", "Traditional Chinese")), Choice("en", Label("英文", "English"))))
_NUMBER = re.compile(r"[+-]?[0-9][0-9.,]*([eE][+-]?[0-9]+)?%?")
_FORMULA_SIGNS = frozenset("=+-@\t\r\n＝＋－＠")  # some versions of Excel take the full-width signs too
_AFTER_SEMICOLON = re.compile(r"(;[ \t]*)([=+\-@＝＋－＠][^;]*)")
_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def xml_text(value: str) -> str:
    """Text for an XML element or attribute (SVG, Office). A character that XML can not hold becomes U+FFFD."""
    clean = _NOT_XML.sub("\ufffd", value)
    for sign, name in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"), ("'", "&#39;")):
        clean = clean.replace(sign, name)
    return clean


def starts_formula(cell: str) -> bool:
    """A spreadsheet program would run a cell that starts like this."""
    return cell[:1] in _FORMULA_SIGNS and not _NUMBER.fullmatch(cell)


def text_cell(cell: str) -> str:
    """An apostrophe keeps a cell that starts like a formula text. So does one after a semicolon inside the cell: where the
    semicolon separates the cells of a CSV file, the rest of the cell would be a cell of its own."""
    kept = _AFTER_SEMICOLON.sub(lambda match: f"{match[1]}'{match[2]}" if starts_formula(match[2]) else match[0], cell)
    return f"'{kept}" if starts_formula(cell) else kept


def csv_file(rows: Iterable[Sequence[object]]) -> bytes:
    """UTF-8 with a byte order mark, so that Excel shows Chinese text."""
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n").writerows([text_cell(str(cell)) for cell in row] for row in rows)
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")


def json_file(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def plain(value: object, limit: int = 300) -> str:
    """One line of text with every Markdown and HTML sign made harmless."""
    text = " ".join(str(value).split())
    text = text if len(text) <= limit else f"{text[:limit]}…"
    return "".join(f"\\{ch}" if ch in "\\`*_[]<>#|~&" else ch for ch in text)


def markdown_table(header: Sequence[object], rows: Iterable[Sequence[object]]) -> list[str]:
    return ["| " + " | ".join(plain(cell) for cell in line) + " |" if line is not None else "|" + " --- |" * len(header)
            for line in (header, None, *rows)] + [""]


def source_line(source: Mapping[str, Any], language: str) -> str:
    """Where a table came from, in words, with its digest."""
    zh = language == "zh"
    if source["kind"] == "typed":
        return f"{'在表單中貼上的表格' if zh else 'Table pasted into the form'}, SHA-256 `{source['sha256']}`"
    sheet = f", {'工作表' if zh else 'sheet'} {plain(source['sheet'])}" if source.get("sheet") else ""
    return (f"{plain(source['title'])} ({plain(source['file_name'])}), {'版本' if zh else 'version'} {source['version']}"
            f"{sheet}, SHA-256 `{source['sha256']}`")
