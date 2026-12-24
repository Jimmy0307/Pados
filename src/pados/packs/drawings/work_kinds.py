# SPDX-License-Identifier: AGPL-3.0-only
"""Two kinds of work for the web: the report of a DXF drawing, and the comparison of two versions of one."""
from __future__ import annotations

from pados.packs.drawings.compare import drawing_compare
from pados.packs.drawings.record import FORMAT
from pados.packs.drawings.report import drawing_report
from pados.work_kinds.contract import (
    FieldKind,
    InputField,
    Label,
    OutputFile,
    Runs,
    WorkKind,
)
from pados.work_kinds.writing import LANGUAGE

_HELP = Label("已匯入的 DXF 檔。DWG 請先在 CAD 軟體中另存為 DXF。", "An imported DXF file. Save a DWG as DXF in your CAD program first.")


def _drawing(name: str, label: Label) -> InputField:
    return InputField(name, FieldKind.DOCUMENTS, label, 1, _HELP, formats=(FORMAT,), exact=(FORMAT,))


WORK_KINDS = (
    WorkKind(
        "DRAWING_REPORT", "1", Label("讀取 DXF 圖面並產生報告", "Report what a DXF drawing says"),
        Label("列出圖層、物件、圖塊與數量、標題欄屬性、文字、尺寸標註（量測值與覆寫文字並列）、單位與範圍，並附簡化預覽。沒有讀取的內容會逐項列出。不使用 AI，也不判斷設計是否正確。",
              "Lists layers, objects, blocks with quantities, title block attributes, texts, dimensions (measured value beside the overridden text), units "
              "and extents, with a simple preview. What was not read is listed. It uses no AI and does not judge the design."),
        Runs.TOOL, inputs=(_drawing("drawing", Label("圖面", "Drawing")), LANGUAGE),
        outputs=(OutputFile("report.md", "text/markdown", Label("圖面報告", "Drawing report")),
                 OutputFile("parts.csv", "text/csv", Label("零件表（圖塊與屬性）", "Parts list (blocks and attributes)")),
                 OutputFile("texts.csv", "text/csv", Label("文字", "Texts")),
                 OutputFile("dimensions.csv", "text/csv", Label("尺寸標註", "Dimensions")),
                 OutputFile("preview.svg", "image/svg+xml", Label("預覽", "Preview"), always=False),
                 OutputFile("result.json", "application/json", Label("完整資料", "Full data"))),
        tool=drawing_report),
    WorkKind(
        "DRAWING_COMPARE", "1", Label("比較 DXF 圖面的兩個版本", "Compare two versions of a DXF drawing"),
        Label("列出圖層、文字、尺寸標註、圖塊、零件數量與屬性、物件類型的新增、移除與變更，並列出沒有比較的項目。不比較圖形的形狀與位置。",
              "Lists what was added, removed and changed in layers, texts, dimensions, blocks, parts with quantities and attributes, and types of objects, and "
              "names what it does not compare, such as the shapes and their positions."),
        Runs.TOOL, inputs=(_drawing("before", Label("之前的版本", "Version before")), _drawing("after", Label("之後的版本", "Version after")), LANGUAGE),
        outputs=(OutputFile("comparison.md", "text/markdown", Label("比較報告", "Comparison")),
                 OutputFile("changes.csv", "text/csv", Label("變更清單", "List of changes")),
                 OutputFile("result.json", "application/json", Label("完整資料", "Full data"))),
        tool=drawing_compare),
)
