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


# --- what a report says about its input -------------------------------------------------------------------------------
_PARTS = {"macros": ("巨集", "macros"), "embedded_objects": ("內嵌物件", "embedded objects"), "media": ("圖片與影音", "pictures and media"),
          "charts": ("圖表", "charts"), "comments": ("註解", "comments"), "headers_footers": ("頁首與頁尾", "headers and footers"),
          "footnotes": ("註腳", "footnotes"), "speaker_notes": ("備忘稿", "speaker notes"), "diagrams": ("SmartArt 圖", "diagrams"),
          "external_links": ("外部連結", "external links"), "pivot_tables": ("樞紐分析表", "pivot tables"),
          "solids": ("3D 實體與曲面", "3D solids and surfaces"), "proxy_objects": ("其他程式的代理物件", "proxy objects of other programs"),
          "external_references": ("外部參考圖檔", "external reference drawings"), "other_objects": ("其他類型的物件", "objects of other types")}
_SAID = {"TEXT_FROM_OCR": ("文字由 OCR 辨識，可能有誤", "the text was recognized by OCR and can contain errors"),
         "FORMULAS_NOT_EVALUATED": ("公式未重新計算，使用上次儲存的值", "formulas were not calculated again; their values are as last saved"),
         "HIDDEN_SHEET_INCLUDED": ("包含隱藏的工作表", "hidden sheets are included"),
         "DRAWING_END_MISSING": ("圖檔沒有結尾標記，可能不完整", "the drawing has no end mark and may be cut off"),
         "HIDDEN_SLIDE_INCLUDED": ("包含隱藏的投影片", "hidden slides are included")}
_COUNTED = {"DRAWING_TEXT_DAMAGED": ("{n} 個文字含有無法解讀的字元（標示為 �）", "{n} texts with characters that could not be read (shown as �)"),
            "DRAWING_TEXT_CUT": ("{n} 個過長的文字被截短", "{n} texts were too long and are cut"),
            "DRAWING_CODE_PAGE_DOUBTFUL": ("文字編碼可能標示錯誤，內容也符合：{n}", "the stated code page may be wrong; the texts also fit: {n}"),
            "DRAWING_COORDINATES_NOT_USABLE": ("{n} 個圖形的座標不是可用的數字", "{n} shapes have coordinates that are no usable numbers"),
            "DRAWING_HIDDEN_OBJECTS": ("{n} 個在圖面中設為隱藏的物件沒有列入", "{n} objects that the drawing hides are left out"),
            "DRAWING_UNSEEN_SIGNS": ("{n} 處文字含有看不見的控制字元，以 [U+…] 標示", "{n} texts with invisible signs, shown as [U+…]"),
            "PAGES_WITHOUT_TEXT": ("{n} 頁沒有可讀的文字", "{n} pages without readable text"),
            "MERGED_CELLS_FOUND": ("檔案有 {n} 處合併儲存格，值只在每處的第一格",
                                   "{n} merged areas in the file; the value is only in the first cell of each"),
            "HIDDEN_ROWS_INCLUDED": ("包含 {n} 個隱藏的列（整份檔案）", "{n} hidden rows are included (in the whole file)"),
            "HIDDEN_COLUMNS_INCLUDED": ("包含 {n} 個隱藏的欄（整份檔案）", "{n} hidden columns are included (in the whole file)")}
_PAGES = {"NO_TEXT_ON_PAGES": (("第 {pages} 頁找不到文字", "no text was found on page {pages}"),
                               ("有 {n} 頁找不到文字：第 {pages} 頁", "no text was found on {n} pages: {pages}")),
          "PAGE_FONTS_MISSING": (("第 {pages} 頁的可能原因：該頁使用的字型不在檔案內，這台電腦也沒有 PADOS 可用的同名字型",
                                  "likely reason on page {pages}: it uses a font that is neither in the file nor among those that PADOS can use on this computer"),
                                 ("第 {pages} 頁（共 {n} 頁）的可能原因：使用的字型不在檔案內，這台電腦也沒有 PADOS 可用的同名字型",
                                  "likely reason on {n} pages ({pages}): they use a font that is neither in the file nor among those that PADOS can use on this computer"))}
_SIGNS = {",": ("逗號", "comma"), ";": ("分號", "semicolon"), "\t": ("Tab", "tab")}


def warning_notes(warnings: Iterable[str], language: str) -> list[str]:
    """The warnings of the import in words; an unknown code is shown as it is."""
    column, notes = int(language == "en"), []
    for warning in warnings:
        code, _, detail = warning.partition(":")
        if code == "NOT_READ":
            notes.append(("匯入時未讀取：", "not read by the import: ")[column] + _PARTS.get(detail, (detail, detail))[column])
        elif code in _PAGES:
            count, _, pages = detail.partition(":")
            notes.append(_PAGES[code][int(count != "1")][column].format(n=count, pages=pages.replace(",", ", ")))
        elif code in _COUNTED:
            notes.append(_COUNTED[code][column].format(n=detail))
        else:
            notes.append(_SAID.get(code, (warning, warning))[column])
    return notes


def input_notes(source: Mapping[str, Any], language: str) -> list[str]:
    """What a person must know about the input of a report: what separated the cells, and the warnings of the import."""
    zh, notes = language == "zh", []
    if sign := _SIGNS.get(str(source.get("separator") or "")):
        how = ("由您選擇" if zh else "chosen by you") if source.get("separator_chosen") else ("由內容判斷" if zh else "found in the text")
        notes.append(f"儲存格的分隔符號：{sign[0]}（{how}）" if zh else f"The cells are separated by: {sign[1]} ({how})")
    if titles := source.get("title_rows"):
        rows, header = ", ".join(map(str, titles)), source["header_row"]
        notes.append(f"第 {rows} 列是合併的標題，不屬於表格；欄位名稱在第 {header} 列" if zh else
                     f"Row {rows} is a merged title and is not part of the table; row {header} holds the column names")
    return [*notes, *warning_notes(source.get("warnings") or (), language)]


def source_line(source: Mapping[str, Any], language: str) -> str:
    """Where a table came from, in words, with its digest."""
    zh = language == "zh"
    if source["kind"] == "typed":
        return f"{'在表單中貼上的表格' if zh else 'Table pasted into the form'}, SHA-256 `{source['sha256']}`"
    sheet = f", {'工作表' if zh else 'sheet'} {plain(source['sheet'])}" if source.get("sheet") else ""
    return (f"{plain(source['title'])} ({plain(source['file_name'])}), {'版本' if zh else 'version'} {source['version']}"
            f"{sheet}, SHA-256 `{source['sha256']}`")
