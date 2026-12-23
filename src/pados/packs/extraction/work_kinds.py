# SPDX-License-Identifier: AGPL-3.0-only
"""Three kinds of work for the web: documents to Markdown, a spreadsheet to CSV, and quotes from documents.

All work on the text the import read (the original file is not kept) and name the version, the digest and the place of
every passage. A row of a spreadsheet that can be read in more than one way is counted, and the outcome is then PARTIAL
and never COMPLETE.
"""
from __future__ import annotations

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
from pados.work_kinds.tables import rows_of
from pados.work_kinds.writing import csv_file, text_cell

def _markdown(document: Document) -> str:
    lines = [f"# {document.title}", "",
             f"> {document.file_name}, version {document.version}, SHA-256 `{document.sha256}`", ""]
    for passage in document.passages:
        lines += [f"<!-- {place(passage).replace('--', '- -')} -->", passage.text, ""]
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
    rows = rows_of(documents[0])
    if not rows:
        raise ToolRefused("WORK_DOCUMENT_HAS_NO_TABLE")
    sheets = list(dict.fromkeys(row.sheet for row in rows))
    width = max(len(row.cells) for row in rows)
    lines = [[*([row.sheet] if len(sheets) > 1 else []), *row.cells, *[""] * (width - len(row.cells))] for row in rows]
    changed = sum(text_cell(cell) != cell for row in rows for cell in row.cells)
    uncertain = sum(not row.certain for row in rows)
    return ToolResult(Outcome.PARTIAL if uncertain else Outcome.COMPLETE,
                      {"table.csv": csv_file(lines)},
                      {"rows": len(rows), "columns": width, "sheets": len(sheets), "uncertain_rows": uncertain,
                       "guarded_cells": changed})


WORK_KINDS = (
    QUOTE_REPORT,
    WorkKind("DOCUMENT_TO_MARKDOWN", "1", Label("把文件轉成 Markdown", "Turn documents into Markdown"),
             Label("把專案知識中的文件（PDF、Word、Excel、HTML 等）的文字整理成一個 Markdown 檔，並標出每段的出處。",
                   "Writes the text of project documents (PDF, Word, Excel, HTML and others) into one Markdown file, "
                   "with the place of every passage."), Runs.TOOL,
             inputs=(InputField("documents", FieldKind.DOCUMENTS, Label("文件", "Documents"), 5),),
             outputs=(OutputFile("documents.md", "text/markdown", Label("Markdown 檔", "Markdown file")),),
             tool=to_markdown),
    WorkKind("SPREADSHEET_TO_CSV", "2", Label("把試算表轉成 CSV", "Turn a spreadsheet into CSV"),
             Label("把 Excel 或 CSV 文件的儲存格寫成一個 CSV 檔。公式只取上次儲存的值。",
                   "Writes the cells of an Excel or CSV document into one CSV file. A formula gives its last saved value."),
             Runs.TOOL,
             inputs=(InputField("document", FieldKind.DOCUMENTS, Label("試算表", "Spreadsheet"), 1,
                                formats=("Excel", "CSV")),),
             outputs=(OutputFile("table.csv", "text/csv", Label("CSV 檔", "CSV file")),), tool=to_csv),
)
