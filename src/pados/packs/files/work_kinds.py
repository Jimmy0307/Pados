# SPDX-License-Identifier: AGPL-3.0-only
"""Office files for the web: a text to Word, a text to slides, and a table to Excel.

There is no PDF: that needs a layout engine and an embedded Chinese font, which PADOS does not carry. Word and
LibreOffice save the Word file as PDF.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pados.packs.files import blocks, excel, python_outline, slides
from pados.packs.files.word import docx
from pados.work_kinds.contract import (
    OUTPUT_MAX_BYTES,
    Document,
    FieldKind,
    InputField,
    Label,
    Outcome,
    OutputFile,
    Runs,
    ToolInput,
    ToolRefused,
    ToolResult,
    WorkKind,
)
from pados.work_kinds.cells import Cell, Marks, marks_of
from pados.work_kinds.tables import (
    SEPARATOR,
    TYPED_MAX_CHARS,
    SheetRow,
    read_document,
    separator_record,
    typed_rows,
)
from pados.work_kinds.writing import LANGUAGE

_TYPES = "application/vnd.openxmlformats-officedocument."
_TEXT_INPUTS = (
    InputField("document", FieldKind.DOCUMENTS, Label("Markdown 或純文字文件", "Markdown or text document"), 1,
               Label("請選一份已匯入的文件，或在下方貼上文字，兩者擇一。", "Choose one imported document, or paste a text below. Not "
                     "both."), required=False, formats=("Markdown", "Text"), exact=("Markdown", "Text")),
    InputField("source", FieldKind.TEXT, Label("或貼上文字", "Or paste a text"), TYPED_MAX_CHARS,
               Label("可使用 Markdown：# 標題、- 清單、**粗體**、表格。", "Markdown works: # heading, - list, **bold**, tables."),
               required=False),
)


def _one(values: Mapping[str, Any], typed: str) -> None:
    if values.get(typed) and values.get("document"):
        raise ToolRefused("SOURCE_GIVEN_TWICE")
    if not values.get(typed) and not values.get("document"):
        raise ToolRefused("SOURCE_MISSING")


def _check_text(values: Mapping[str, Any]) -> None:
    _one(values, "source")
    if values.get("source"):
        blocks.parse(str(values["source"]))


def _check_table(values: Mapping[str, Any]) -> None:
    _one(values, "table")
    if values.get("table"):
        typed_rows(str(values["table"]), str(values.get("separator") or ""))


def _check_places(values: Mapping[str, Any]) -> None:
    python_outline.places(str(values.get("paths") or ""))


def original(document: Document) -> str:
    """The lines of an imported text as they are in the file, with their white space and at their old places."""
    lines: list[str] = []
    for passage in document.passages:
        if not isinstance(passage.source, str):
            raise ToolRefused("WORK_DOCUMENT_IMPORT_AGAIN", document.title[:80])
        lines += [""] * (int(passage.anchor["line_start"]) - 1 - len(lines))  # a passage without any text is not stored
        lines += passage.source.split("\n")
    return "\n".join(lines)


def _parsed(given: ToolInput) -> tuple[blocks.Parsed, dict[str, Any]]:
    documents = given.documents.get("document", ())
    _one({**given.values, "document": documents}, "source")
    if documents and documents[0].format == "Text":
        parsed = blocks.plain_text(original(documents[0]))
    else:
        parsed = blocks.parse(original(documents[0]) if documents else str(given.values["source"]))
    if not parsed.blocks:
        raise ToolRefused("SOURCE_MISSING")
    facts = {"source_sha256": documents[0].sha256, "source_version": documents[0].version} if documents else {}
    return parsed, {**facts, "pictures_left_out": parsed.pictures}


def _made(name: str, data: bytes, facts: Mapping[str, Any], left_out: int = 0) -> ToolResult:
    if len(data) > OUTPUT_MAX_BYTES:
        raise ToolRefused("OUTPUT_TOO_LARGE")
    return ToolResult(Outcome.PARTIAL if left_out else Outcome.COMPLETE, {name: data}, facts)


def to_word(given: ToolInput) -> ToolResult:
    parsed, facts = _parsed(given)
    return _made("document.docx", docx(given.title, parsed.blocks), {**facts, "blocks": len(parsed.blocks)}, parsed.pictures)


def to_slides(given: ToolInput) -> ToolResult:
    parsed, facts = _parsed(given)
    try:
        made = slides.slides_of(given.title, parsed.blocks)
    except slides.TooWide:
        raise ToolRefused("SLIDE_TABLE_TOO_WIDE", str(slides.TABLE_COLUMNS_MAX)) from None
    if len(made) > slides.SLIDES_MAX:
        raise ToolRefused("SLIDES_TOO_MANY", str(slides.SLIDES_MAX))
    return _made("slides.pptx", slides.pptx(given.title, made), {**facts, "slides": len(made)}, parsed.pictures)


def _sheet(name: str, rows: Sequence[SheetRow], separator: str) -> excel.Sheet:
    """Every row at its old place, so an empty row stays one."""
    placed: list[tuple[Cell, ...]] = []
    for row in rows:
        placed += [()] * (row.number - 1 - len(placed))
        placed.append(row.cells)
    return excel.Sheet(name, tuple(placed), marks_of((cell for row in placed[1:] for cell in row), separator))


def _sheets(given: ToolInput) -> tuple[list[excel.Sheet], dict[str, Any]]:
    """The sheets, and what separated the cells of a CSV file or a pasted table."""
    documents, chosen = given.documents.get("document", ()), str(given.values.get("separator") or "")
    _one({**given.values, "document": documents}, "table")
    if not documents or documents[0].format == "CSV":
        found, sign = read_document(documents[0], chosen) if documents else typed_rows(str(given.values["table"]), chosen)
        return [_sheet(documents[0].title if documents else given.title, found, sign)], separator_record(sign, chosen)
    grids = [block for block in blocks.parse(original(documents[0])).blocks if isinstance(block, blocks.Grid)]
    return [excel.Sheet(f"Table {number}", rows := tuple(tuple(Cell(blocks.words(cell)) for cell in row) for row in grid.rows),
                        _marks(rows)) for number, grid in enumerate(grids, start=1)], {}


def _marks(rows: Sequence[Sequence[Cell]]) -> Marks:
    return marks_of((cell for row in rows[1:] for cell in row), "")


def to_excel(given: ToolInput) -> ToolResult:
    found, separator = _sheets(given)
    sheets = [sheet for sheet in found if any(cell.text for row in sheet.rows for cell in row)]
    if not sheets:
        raise ToolRefused("WORK_DOCUMENT_HAS_NO_TABLE")
    cells = [cell.text for sheet in sheets for row in sheet.rows for cell in row]
    if (len(sheets) > excel.SHEETS_MAX or any(len(cell) > excel.CELL_CHARS_MAX for cell in cells)
            or any(len(sheet.rows) > excel.ROWS_MAX or max(map(len, sheet.rows)) > excel.COLUMNS_MAX for sheet in sheets)):
        raise ToolRefused("TABLE_TOO_LARGE")
    numbers = sum(excel.as_number(cell, sheet.marks) is not None for sheet in sheets for row in sheet.rows[1:] for cell in row)
    return _made("table.xlsx", excel.xlsx(given.title, sheets), {
        "sheets": len(sheets), "rows": sum(len(sheet.rows) for sheet in sheets), "number_cells": numbers, **separator})


WORK_KINDS = (
    WorkKind(
        "TEXT_TO_WORD", "2", Label("把文字轉成 Word 文件", "Turn a text into a Word document"),
        Label("把 Markdown 或純文字做成 .docx，標題、清單與表格都可編輯。圖片不會放入，連結會寫成文字。需要 PDF 時，請用 Word 或 LibreOffice 開啟後另存。",
              "Makes a .docx from Markdown or plain text, with headings, lists and tables you can edit. Pictures are left out "
              "and links are written as text. For a PDF, open the file in Word or LibreOffice and save it as PDF."),
        Runs.TOOL, inputs=_TEXT_INPUTS,
        outputs=(OutputFile("document.docx", f"{_TYPES}wordprocessingml.document", Label("Word 文件", "Word document")),),
        tool=to_word, check=_check_text),
    WorkKind(
        "TEXT_TO_SLIDES", "2", Label("把文字轉成 PowerPoint 簡報", "Turn a text into PowerPoint slides"),
        Label("每個 # 或 ## 標題成為一張投影片；內容太長時會接到下一張，不會刪減。版面是簡單的白底黑字。圖片不會放入。",
              "Every # or ## heading becomes a slide. What does not fit goes on the next slide; nothing is cut. The design is "
              "plain black on white. Pictures are left out."),
        Runs.TOOL, inputs=_TEXT_INPUTS,
        outputs=(OutputFile("slides.pptx", f"{_TYPES}presentationml.presentation", Label("簡報", "Slides")),),
        tool=to_slides, check=_check_text),
    WorkKind(
        "TABLE_TO_EXCEL", "4", Label("把表格轉成 Excel 檔", "Turn a table into an Excel file"),
        Label("把貼上的表格、CSV 文件，或 Markdown 文件中的每個表格做成 .xlsx。數字成為數字；像 007、1.10、1E5 這樣的寫法，以及看不出是千分位還是小數的 1,234，保持為文字；公式也是文字。",
              "Makes a .xlsx from a pasted table, a CSV document, or every table of a Markdown document. Numbers become "
              "numbers. What would change stays text: 007, 1.10, 1E5, a 1,234 that could mean two numbers, and formulas."),
        Runs.TOOL,
        inputs=(InputField("document", FieldKind.DOCUMENTS, Label("CSV 或 Markdown 文件", "CSV or Markdown document"), 1,
                           Label("請選一份已匯入的文件，或在下方貼上表格，兩者擇一。",
                                 "Choose one imported document, or paste the table below. Not both."), required=False,
                           formats=("CSV", "Markdown"), exact=("CSV", "Markdown")),
                InputField("table", FieldKind.TEXT, Label("或貼上表格", "Or paste the table"), TYPED_MAX_CHARS,
                           Label("每行一列，以 Tab、逗號或分號分隔。", "One row on each line, with tabs, commas or semicolons."),
                           required=False), SEPARATOR),
        outputs=(OutputFile("table.xlsx", f"{_TYPES}spreadsheetml.sheet", Label("Excel 檔", "Excel file")),),
        tool=to_excel, check=_check_table),
    WorkKind(
        "PYTHON_SYMBOLS", "1", Label("列出 Python 檔案的類別與函式", "List the classes and functions of Python files"),
        Label("讀取專案資料夾中的 .py 檔，列出每個類別、函式、行號與匯入的模組。只讀取，不會執行任何程式。",
              "Reads the .py files of the project folder and lists every class and function with its lines, and what each file "
              "imports. It only reads; no program is run."),
        Runs.TOOL,
        inputs=(InputField("paths", FieldKind.TEXT, Label("資料夾或檔案", "Folders or files"), 1500,
                           Label("每行一個，相對於專案資料夾，例如 src/app。留空則讀取整個專案。",
                                 "One on each line, relative to the project folder, for example src/app. Leave it empty for the "
                                 "whole project."), required=False), LANGUAGE),
        outputs=(OutputFile("python-symbols.md", "text/markdown", Label("報告", "Report")),
                 OutputFile("python-symbols.csv", "text/csv", Label("表格", "Table"))),
        tool=python_outline.outline_project, check=_check_places),
)
