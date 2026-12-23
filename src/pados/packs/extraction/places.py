# SPDX-License-Identifier: AGPL-3.0-only
"""Where a passage is in its original file, and what the import did not read, in a few words."""
from __future__ import annotations

from pados.work_kinds.contract import Document, Passage

_PARTS = {"macros": ("巨集", "macros"), "embedded_objects": ("內嵌物件", "embedded objects"), "media": ("圖片與影音", "pictures and media"),
          "charts": ("圖表", "charts"), "comments": ("註解", "comments"), "headers_footers": ("頁首與頁尾", "headers and footers"),
          "footnotes": ("註腳", "footnotes"), "speaker_notes": ("備忘稿", "speaker notes"), "diagrams": ("SmartArt 圖", "diagrams"),
          "external_links": ("外部連結", "external links"), "pivot_tables": ("樞紐分析表", "pivot tables")}
_SAID = {"TEXT_FROM_OCR": ("文字由 OCR 辨識，可能有誤", "the text was recognized by OCR and can contain errors"),
         "FORMULAS_NOT_EVALUATED": ("公式為上次儲存的值", "formulas have their last saved value"),
         "HIDDEN_SHEET_INCLUDED": ("包含隱藏的工作表", "hidden sheets are included"),
         "HIDDEN_SLIDE_INCLUDED": ("包含隱藏的投影片", "hidden slides are included")}


def import_notes(document: Document, language: str) -> list[str]:
    """The warnings of the import in words; an unknown code is shown as it is."""
    column, notes = int(language == "en"), []
    for warning in document.warnings:
        code, _, detail = warning.partition(":")
        if code == "NOT_READ":
            notes.append(("匯入時未讀取：", "not read by the import: ")[column] + _PARTS.get(detail, (detail, detail))[column])
        elif code == "PAGES_WITHOUT_TEXT":
            notes.append((f"{detail} 頁沒有可讀的文字", f"{detail} pages without readable text")[column])
        else:
            notes.append(_SAID.get(code, (warning, warning))[column])
    return notes


def place(passage: Passage) -> str:
    anchor = passage.anchor
    kind = anchor.get("kind")
    if kind == "page":
        return f"page {anchor['page']}"
    if kind == "slide":
        return f"slide {anchor['slide']}{' (speaker notes)' if anchor.get('part') == 'notes' else ''}"
    if kind == "cells":
        return f"{anchor['sheet']}!{anchor['range']}" if anchor.get("sheet") else str(anchor["range"])
    if kind == "json":
        return str(anchor["path"])
    first, last = ("line_start", "line_end") if kind == "lines" else ("block_start", "block_end")
    return f"{'lines' if kind == 'lines' else 'blocks'} {anchor[first]}-{anchor[last]}"
