# SPDX-License-Identifier: AGPL-3.0-only
"""Three kinds of work for the web: documents to Markdown, a spreadsheet to CSV, and quotes from documents.

All work on the text the import read (the original file is not kept) and name the version, the digest and the place of
every passage. A row of a spreadsheet that can be read in more than one way is counted, and the outcome is then PARTIAL
and never COMPLETE.
"""
from __future__ import annotations

from pados.packs.extraction.evidence_pack import EVIDENCE_PACK
from pados.packs.extraction.places import place
from pados.packs.extraction.quotes import QUOTE_REPORT
from pados.work_kinds.contract import (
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
from pados.work_kinds.tables import SEPARATOR, read_document, separator_record, sheets_of, title_rows
from pados.work_kinds.writing import csv_file, input_notes, text_cell, warning_notes

def _markdown(document: Document) -> str:
    lines = [f"# {document.title}", "",
             f"> {document.file_name}, version {document.version}, SHA-256 `{document.sha256}`",
             *(f"> {zh} / {en}" for zh, en in zip(warning_notes(document.warnings, "zh"), warning_notes(document.warnings, "en"), strict=True)), ""]
    for passage in document.passages:
        lines += [f"<!-- {place(passage).replace('--', '- -')} -->", passage.source if isinstance(passage.source, str) else passage.text, ""]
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
def to_csv(given: ToolInput) -> ToolResult:
    documents = given.documents.get("document", ())
    if len(documents) != 1:
        raise ToolRefused("WORK_INPUT_MISSING")
    chosen = str(given.values.get("separator") or "")
    rows, sign = read_document(documents[0], chosen)
    if not rows:
        raise ToolRefused("WORK_DOCUMENT_HAS_NO_TABLE")
    sheets = sheets_of(rows)
    for sheet in sheets.values():
        title_rows(sheet)  # refuses merged cells inside a table; a title stays a row of the CSV file
    width = max(len(row.cells) for row in rows)
    lines = [[*([row.sheet] if len(sheets) > 1 else []), *row.texts, *[""] * (width - len(row.cells))] for row in rows]
    changed = sum(text_cell(cell) != cell for row in rows for cell in row.texts)
    separator = separator_record(sign, chosen)
    files = {"table.csv": csv_file(lines)}
    if any(notes := [input_notes({"warnings": documents[0].warnings, **separator}, language) for language in ("zh", "en")]):
        files["notes.txt"] = "\n".join([documents[0].title, *(f"- {note}" for part in notes for note in part), ""]).encode("utf-8")
    return ToolResult(Outcome.COMPLETE, files, {
        "rows": len(rows), "columns": width, "sheets": len(sheets), "guarded_cells": changed, **separator})


WORK_KINDS = (
    QUOTE_REPORT,
    EVIDENCE_PACK,
    WorkKind("DOCUMENT_TO_MARKDOWN", "3", Label("把文件轉成 Markdown", "Turn documents into Markdown"),
             Label("把專案知識中的文件（PDF、Word、Excel、HTML 等）的文字整理成一個 Markdown 檔，並標出每段的出處。",
                   "Writes the text of project documents (PDF, Word, Excel, HTML and others) into one Markdown file, "
                   "with the place of every passage."), Runs.TOOL,
             inputs=(InputField("documents", FieldKind.DOCUMENTS, Label("文件", "Documents"), 5, exact=("Markdown", "Text")),),
             outputs=(OutputFile("documents.md", "text/markdown", Label("Markdown 檔", "Markdown file")),),
             tool=to_markdown),
    WorkKind("SPREADSHEET_TO_CSV", "5", Label("把試算表轉成 CSV", "Turn a spreadsheet into CSV"),
             Label("把 Excel 或 CSV 文件的儲存格寫成一個 CSV 檔。公式只取上次儲存的值；完全空白的列不寫入。",
                   "Writes the cells of an Excel or CSV document into one CSV file. A formula gives its last saved "
                   "value; rows that are completely empty are left out."),
             Runs.TOOL,
             inputs=(InputField("document", FieldKind.DOCUMENTS, Label("試算表", "Spreadsheet"), 1,
                                formats=("Excel", "CSV"), exact=("Excel", "CSV")), SEPARATOR),
             outputs=(OutputFile("table.csv", "text/csv", Label("CSV 檔", "CSV file")),
                      OutputFile("notes.txt", "text/plain", Label("關於來源檔案", "About the source file"), always=False)),
             tool=to_csv),
)
