# SPDX-License-Identifier: AGPL-3.0-only
"""Two kinds of work for the web: documents to Markdown, and a spreadsheet to CSV.

Both work on the text the import read (the original file is not kept) and name the version, the digest and the place
of every passage. The importer writes a sheet row as ``A7: value | B7: value`` and a CSV row as ``name: value | ...``;
``rows_of`` turns that back into cells. A row that can be read in more than one way is counted, and the outcome is
then PARTIAL and never COMPLETE.
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass

from pados.work_kinds.contract import (
    Document,
    FieldKind,
    InputField,
    Label,
    Outcome,
    OutputFile,
    Passage,
    Runs,
    ToolInput,
    ToolRefused,
    ToolResult,
    WorkKind,
)

_SHEET_ROW = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6}): ")
_NO_VALUE = "(formula without a saved value)"
_NUMBER = re.compile(r"[+-]?[0-9][0-9.,]*([eE][+-]?[0-9]+)?%?")
_COLUMNS_MAX = 16_384


@dataclass(frozen=True)
class SheetRow:
    sheet: str
    cells: tuple[str, ...]
    certain: bool = True


def _place(passage: Passage) -> str:
    anchor = passage.anchor
    kind = anchor.get("kind")
    if kind == "page":
        return f"page {anchor['page']}"
    if kind == "cells":
        return f"{anchor['sheet']}!{anchor['range']}" if anchor.get("sheet") else str(anchor["range"])
    if kind == "json":
        return str(anchor["path"])
    first, last = ("line_start", "line_end") if kind == "lines" else ("block_start", "block_end")
    return f"{'lines' if kind == 'lines' else 'blocks'} {anchor[first]}-{anchor[last]}"


def _markdown(document: Document) -> str:
    lines = [f"# {document.title}", "",
             f"> {document.file_name}, version {document.version}, SHA-256 `{document.sha256}`", ""]
    for passage in document.passages:
        lines += [f"<!-- {_place(passage).replace('--', '- -')} -->", passage.text, ""]
    return "\n".join(lines)


def to_markdown(given: ToolInput) -> ToolResult:
    documents = given.documents.get("documents", ())
    if not documents:
        raise ToolRefused("WORK_INPUT_MISSING")
    text = "\n\n".join(_markdown(document) for document in documents)
    empty = [document.title for document in documents if not any(item.text.strip() for item in document.passages)]
    return ToolResult(Outcome.PARTIAL if empty else Outcome.COMPLETE, {"documents.md": text.encode("utf-8")},
                      {"documents": len(documents), "passages": sum(len(item.passages) for item in documents),
                       "characters": sum(len(one.text) for item in documents for one in item.passages),
                       "without_text": len(empty)})


# --- spreadsheets -----------------------------------------------------------------------------------------------------
def _column(name: str) -> int:
    value = 0
    for letter in name:
        value = value * 26 + ord(letter) - 64
    return value


def _sheet_lines(text: str) -> Iterator[str]:
    """One item for each row; a line that does not start a row belongs to the cell before it."""
    current: str | None = None
    for line in text.split("\n"):
        if _SHEET_ROW.match(line):
            if current is not None:
                yield current
            current = line
        else:
            current = line if current is None else f"{current}\n{line}"
    if current is not None:
        yield current


def _sheet_row(sheet: str, line: str) -> SheetRow:
    start = _SHEET_ROW.match(line)
    if start is None:
        return SheetRow(sheet, (line,), certain=False)
    parts = re.split(rf" \| (?=[A-Z]{{1,3}}{start[2]}: )", line)
    cells: dict[int, str] = {}
    for part in parts:
        name, _, value = part.partition(": ")
        cells[_column(name.removesuffix(start[2]))] = value
    order = [_column(part.partition(": ")[0].removesuffix(start[2])) for part in parts]
    width = max(order)
    if width > _COLUMNS_MAX:
        return SheetRow(sheet, (line,), certain=False)
    certain = order == sorted(set(order)) and _NO_VALUE not in cells.values()
    return SheetRow(sheet, tuple(cells.get(number, "") for number in range(1, width + 1)), certain)


def _csv_rows(text: str) -> Iterator[SheetRow]:
    lines = text.split("\n")
    header = lines[0].split(" | ")
    first, records = f"{header[0]}: ", [lines[0]]
    for line in lines[1:]:
        # With named cells every record starts with the first name; any other line continues the record before it.
        if line.startswith(first) or not any(item.startswith(first) for item in lines[1:]):
            records.append(line)
        else:
            records[-1] += f"\n{line}"
    named = re.compile(r" \| ".join(rf"{re.escape(name)}: (.*?)" for name in header), re.DOTALL)
    yield SheetRow("", tuple(header))
    for record in records[1:]:
        match = named.fullmatch(record)
        cells = match.groups() if match else tuple(record.split(" | "))
        doubtful = any(f" | {name}: " in cell for cell in cells for name in header[1:])
        yield SheetRow("", tuple(str(cell) for cell in cells), len(cells) == len(header) and not doubtful)


def rows_of(document: Document) -> list[SheetRow]:
    if document.format != "Excel":
        return list(_csv_rows("\n".join(item.text for item in document.passages)))
    return [_sheet_row(str(item.anchor.get("sheet") or ""), line)
            for item in document.passages for line in _sheet_lines(item.text)]


def _guarded(cell: str) -> str:
    """A spreadsheet program would run a cell that starts like a formula; an apostrophe keeps it text."""
    return f"'{cell}" if cell[:1] in {"=", "+", "-", "@", "\t", "\r"} and not _NUMBER.fullmatch(cell) else cell


def to_csv(given: ToolInput) -> ToolResult:
    documents = given.documents.get("document", ())
    if len(documents) != 1:
        raise ToolRefused("WORK_INPUT_MISSING")
    rows = rows_of(documents[0])
    if not rows:
        raise ToolRefused("WORK_DOCUMENT_HAS_NO_TABLE")
    sheets = list(dict.fromkeys(row.sheet for row in rows))
    width = max(len(row.cells) for row in rows)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    kept_as_text = 0
    for row in rows:
        cells = [_guarded(cell) for cell in row.cells]
        kept_as_text += sum(new != old for new, old in zip(cells, row.cells, strict=True))
        writer.writerow([*([row.sheet] if len(sheets) > 1 else []), *cells, *[""] * (width - len(cells))])
    uncertain = sum(not row.certain for row in rows)
    return ToolResult(Outcome.PARTIAL if uncertain else Outcome.COMPLETE,
                      {"table.csv": b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")},
                      {"rows": len(rows), "columns": width, "sheets": len(sheets), "uncertain_rows": uncertain,
                       "guarded_cells": kept_as_text})


WORK_KINDS = (
    WorkKind("DOCUMENT_TO_MARKDOWN", "1", Label("把文件轉成 Markdown", "Turn documents into Markdown"),
             Label("把專案知識中的文件（PDF、Word、Excel、HTML 等）的文字整理成一個 Markdown 檔，並標出每段的出處。",
                   "Writes the text of project documents (PDF, Word, Excel, HTML and others) into one Markdown file, "
                   "with the place of every passage."), Runs.TOOL,
             inputs=(InputField("documents", FieldKind.DOCUMENTS, Label("文件", "Documents"), 5),),
             outputs=(OutputFile("documents.md", "text/markdown", Label("Markdown 檔", "Markdown file")),),
             tool=to_markdown),
    WorkKind("SPREADSHEET_TO_CSV", "1", Label("把試算表轉成 CSV", "Turn a spreadsheet into CSV"),
             Label("把 Excel 或 CSV 文件的儲存格寫成一個 CSV 檔。公式只取上次儲存的值。",
                   "Writes the cells of an Excel or CSV document into one CSV file. A formula gives its last saved value."),
             Runs.TOOL,
             inputs=(InputField("document", FieldKind.DOCUMENTS, Label("試算表", "Spreadsheet"), 1,
                                formats=("Excel", "CSV")),),
             outputs=(OutputFile("table.csv", "text/csv", Label("CSV 檔", "CSV file")),), tool=to_csv),
)
