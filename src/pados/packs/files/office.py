# SPDX-License-Identifier: AGPL-3.0-only
"""Text and cells of .docx, .pptx, .xlsx and .csv files, each with a position a reader can go back to.

Only the standard library is used. Macros, links and embedded objects are never opened; parts that hold content this
reader does not return are listed in ``not_read``, so an incomplete result is never presented as complete.
"""
from __future__ import annotations

import csv
import datetime
import io
import posixpath
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree as ET

from pados.packs.files.errors import ReadError
from pados.work_kinds.cells import separated, separator_of

MAX_PARTS = 10_000
MAX_PART_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_SLIDE_TAGS = 2_000_000  # of one slide; a small file can hold millions of empty shapes
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_YES = ("1", "true")
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>")
_NOT_READ: dict[str, str | tuple[str, ...]] = {"macros": "vbaProject", "embedded_objects": "/embeddings/", "media": "/media/", "charts": "/charts/",
             "comments": "comments", "headers_footers": ("/header", "/footer"), "footnotes": ("/footnotes", "/endnotes"),
             "speaker_notes": "/notesSlides/", "diagrams": "/diagrams/", "external_links": "/externalLinks/",
             "pivot_tables": "/pivotTables/"}


class _Package:
    """A ZIP read with hard limits on what is actually decompressed, whatever its directory claims."""

    def __init__(self, data: bytes) -> None:
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError, NotImplementedError):
            raise ReadError("OFFICE_FORMAT_UNSUPPORTED") from None
        self.names = self._zip.namelist()
        if len(self.names) > MAX_PARTS or len(set(self.names)) != len(self.names):
            raise ReadError("OFFICE_FILE_DAMAGED")
        self._left = MAX_TOTAL_BYTES

    def xml(self, name: str, tags: int = 0) -> ET.Element:
        """``tags``: refuse a part with more tags than this before anything is built from it."""
        limit = min(MAX_PART_BYTES, self._left)
        try:
            with self._zip.open(name) as part:
                data = part.read(limit + 1)
        except (KeyError, RuntimeError, OSError, EOFError, zipfile.BadZipFile, NotImplementedError, ValueError):
            raise ReadError("OFFICE_FILE_DAMAGED") from None
        except Exception as exc:  # zlib.error and lzma errors share no base class
            raise ReadError("OFFICE_FILE_DAMAGED") from exc
        if len(data) > limit:
            raise ReadError("FILES_INPUT_TOO_LARGE")
        self._left -= len(data)
        try:
            text = _DECLARATION.sub("", data.decode("utf-8-sig"), count=1)
        except UnicodeDecodeError:
            raise ReadError("OFFICE_XML_REFUSED") from None
        if "<!DOCTYPE" in text or "<!ENTITY" in text:  # Office never writes one; entities could expand without limit
            raise ReadError("OFFICE_XML_REFUSED")
        if tags and text.count("<") > tags:
            raise ReadError("FILES_INPUT_TOO_LARGE")
        try:
            return ET.fromstring(text)
        except (ET.ParseError, ValueError):
            raise ReadError("OFFICE_FILE_DAMAGED") from None

    def targets(self, name: str) -> dict[str, str]:
        """Relationship id -> part name, for internal targets only."""
        folder, base = posixpath.split(name)
        rels = f"{folder}/_rels/{base}.rels"
        if rels not in self.names:
            return {}
        return {str(item.get("Id")): posixpath.normpath(posixpath.join(folder, str(item.get("Target")))).lstrip("/")
                if not str(item.get("Target")).startswith("/") else str(item.get("Target")).lstrip("/")
                for item in self.xml(rels).iter(_REL) if item.get("TargetMode") != "External"}

    def not_read(self) -> list[str]:
        def found(markers: str | tuple[str, ...]) -> bool:
            wanted = (markers,) if isinstance(markers, str) else markers
            return any(marker in f"/{name}" for name in self.names for marker in wanted)

        return sorted(label for label, markers in _NOT_READ.items() if found(markers))


def read_office(data: bytes, media_type: str) -> dict[str, Any]:
    if media_type == "text/csv":
        return _csv(data)
    package = _Package(data)
    for part, reader in (("word/document.xml", _docx), ("ppt/presentation.xml", _pptx), ("xl/workbook.xml", _xlsx)):
        if part in package.names:
            try:
                result = reader(package, part)
            except RecursionError:  # parts nested in each other thousands of times
                raise ReadError("FILES_INPUT_TOO_LARGE") from None
            read = set(result.pop("read", ()))
            return {**result, "not_read": [label for label in package.not_read() if label not in read]}
    raise ReadError("OFFICE_FORMAT_UNSUPPORTED")


# -- Word ----------------------------------------------------------------------------------------------------------
def _word_text(node: ET.Element) -> str:
    """Visible text of one paragraph. Deleted tracked changes use ``w:delText`` and are not visible text."""
    marks = {f"{_W}tab": "\t", f"{_W}br": "\n", f"{_W}cr": "\n", f"{_W}noBreakHyphen": "-"}
    return "".join(item.text or "" if item.tag == f"{_W}t" else marks.get(item.tag, "") for item in node.iter())


def _word_blocks(parent: ET.Element) -> Iterator[ET.Element]:
    for node in parent:
        if node.tag in (f"{_W}p", f"{_W}tbl"):
            yield node
        elif node.tag == f"{_W}sdt":  # content controls wrap ordinary blocks
            for content in node.findall(f"{_W}sdtContent"):
                yield from _word_blocks(content)


def _docx(package: _Package, part: str) -> dict[str, Any]:
    body = package.xml(part).find(f"{_W}body")
    blocks: list[dict[str, Any]] = []
    for index, node in enumerate(_word_blocks(body) if body is not None else (), start=1):
        if node.tag == f"{_W}p":
            style = node.find(f"{_W}pPr/{_W}pStyle")
            if text := _word_text(node):
                blocks.append({"at": f"block {index}", "text": text,
                               "style": style.get(f"{_W}val", "") if style is not None else ""})
        else:
            rows = [["\n".join(_word_text(line) for line in cell.iter(f"{_W}p")) for cell in row.findall(f"{_W}tc")]
                    for row in node.findall(f"{_W}tr")]
            blocks.append({"at": f"block {index}", "rows": rows})
    merged = sum(node.tag == f"{_W}gridSpan" and node.get(f"{_W}val") not in ("0", "1")
                 or node.tag == f"{_W}vMerge" and node.get(f"{_W}val") == "restart" for node in body.iter()) if body is not None else 0
    return {"format": "docx", "blocks": blocks, "merged": merged}


# -- PowerPoint ----------------------------------------------------------------------------------------------------
_FURNITURE = {"sldNum", "dt", "ftr", "hdr", "sldImg"}  # slide number, date, footer: the same on every slide


def _slide_shapes(node: ET.Element) -> Iterator[tuple[str, ET.Element]]:
    """(placeholder type, shape or table) in document order. Of two versions of one shape only the first is read."""
    for item in node:
        if item.tag == f"{_MC}AlternateContent":
            choice = item.find(f"{_MC}Choice")
            yield from _slide_shapes(choice) if choice is not None else ()
        elif item.tag == f"{_P}grpSp":
            yield from _slide_shapes(item)
        elif item.tag in (f"{_P}sp", f"{_P}graphicFrame"):
            holder = item.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
            yield holder.get("type", "obj") if holder is not None else "", item


def _slide_text(node: ET.Element) -> str:
    marks = {f"{_A}br": "\n", f"{_A}tab": "\t"}
    lines = ("".join(run.text or "" if run.tag == f"{_A}t" else marks.get(run.tag, "") for run in paragraph.iter())
             for paragraph in node.iter(f"{_A}p"))
    return "\n".join(line for line in lines if line.strip())


def _slide(root: ET.Element) -> tuple[str, str]:
    """(title, all text)."""
    tree = root.find(f"{_P}cSld/{_P}spTree")
    if tree is None:
        return "", _slide_text(root)
    title, parts = "", []
    for holder, shape in _slide_shapes(tree):
        rows = [" | ".join(_slide_text(cell).replace("\n", " ") for cell in row.findall(f"{_A}tc")) for row in shape.iter(f"{_A}tr")]
        text = "\n".join(rows) if rows else _slide_text(shape)
        if holder in ("title", "ctrTitle") and not title:
            title = " ".join(text.split())
        if text and holder not in _FURNITURE:
            parts.append(text)
    return title, "\n".join(parts)


def _pptx(package: _Package, part: str) -> dict[str, Any]:
    targets, blocks, noted, merged = package.targets(part), [], set(), 0
    for number, slide in enumerate(package.xml(part).iter(f"{_P}sldId"), start=1):
        name = targets.get(str(slide.get(f"{_R}id")))
        if name is None:
            raise ReadError("OFFICE_FILE_DAMAGED")
        root = package.xml(name, MAX_SLIDE_TAGS)
        title, text = _slide(root)
        merged += sum(cell.get("gridSpan", "1") != "1" or cell.get("rowSpan", "1") != "1" for cell in root.iter(f"{_A}tc"))
        pages = [target for target in package.targets(name).values() if "/notesSlides/" in f"/{target}"]
        noted.update(pages)
        blocks.append({"at": f"slide {number}", "text": text, "title": title, "hidden": root.get("show") in ("0", "false"),
                       "notes": "\n".join(notes for page in pages if (notes := _slide(package.xml(page, MAX_SLIDE_TAGS))[1]))})
    all_notes = {item for item in package.names if "/notesSlides/" in f"/{item}" and not item.endswith(".rels")}
    return {"format": "pptx", "blocks": blocks, "merged": merged, "read": ["speaker_notes"] if all_notes <= noted else []}


# -- Excel ---------------------------------------------------------------------------------------------------------
def _shared(package: _Package, targets: dict[str, str]) -> list[str]:
    name = next((item for item in targets.values() if item.endswith("sharedStrings.xml")), None)
    if name is None or name not in package.names:
        return []
    return [_plain(item) for item in package.xml(name).findall(f"{_S}si")]


def _plain(item: ET.Element) -> str:
    """Text without the phonetic guides (``rPh``) that East Asian workbooks store next to it."""
    return "".join(node.text or "" for node in (*item.findall(f"{_S}t"), *item.findall(f"{_S}r/{_S}t")))


DAY, CLOCK, LENGTH = "day", "clock", "length"  # what a number format shows: a date, a time of day, a length of time
_BUILT_IN = {**dict.fromkeys((*range(14, 18), 22, *range(27, 32), *range(34, 37), *range(50, 59)), DAY),
             **dict.fromkeys((18, 19, 20, 21, 32, 33, 45, 47), CLOCK), 46: LENGTH}
_NOT_CODE = re.compile(r'"[^"]*"|\\.|[_*].|\[[^\]]*\]')


def _shown_as(code: str) -> str:
    if re.search(r"\[(?:h+|m+|s+)\]", code.lower()):  # [h] counts the hours beyond a day
        return LENGTH
    letters = _NOT_CODE.sub("", code).lower().replace("general", "")
    return DAY if re.search("[dy]", letters) or "m" in letters and not re.search("[hs]", letters) else \
        CLOCK if re.search("[hs]", letters) else ""


def _time_styles(package: _Package, targets: dict[str, str]) -> list[str]:
    """For every cell style: DAY, CLOCK, LENGTH, or "" for an ordinary number."""
    name = next((item for item in targets.values() if item.endswith("styles.xml")), None)
    if name is None or name not in package.names:
        return []
    root = package.xml(name)
    codes = {str(item.get("numFmtId")): str(item.get("formatCode")) for item in root.iter(f"{_S}numFmt")}

    def style(number: str) -> str:
        return _shown_as(codes[number]) if number in codes else _BUILT_IN.get(int(number), "") if number.isdecimal() else ""

    return [style(str(item.get("numFmtId", "0"))) for item in root.findall(f"{_S}cellXfs/{_S}xf")]


def _length(value: str) -> str | None:
    """36:00:00 for one and a half days: Excel stores a length of time in days, which nobody sees there."""
    try:
        thousandths = round(abs(float(value)) * 86_400_000)
    except (ValueError, OverflowError):
        return None
    seconds, rest = divmod(thousandths, 1000)
    return (f"{'-' if thousandths and float(value) < 0 else ''}{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
            + (f".{rest:03d}" if rest else ""))


def _date(value: str, since_1904: bool, clock_only: bool) -> str | None:
    """The day and time that a serial number stands for, or None when it stands for none."""
    try:
        serial = float(value)
    except ValueError:
        return None
    if not 0 <= serial < 2_958_466 or not since_1904 and 60 <= serial < 61:  # Excel's 29 February 1900 never was
        return None
    first = datetime.datetime(1904, 1, 1) if since_1904 else datetime.datetime(1899, 12, 31 if serial < 60 else 30)
    try:
        moment = first + round(serial * 86_400_000) * datetime.timedelta(milliseconds=1)
    except OverflowError:
        return None
    clock = moment.strftime("%H:%M:%S") + (f".{moment.microsecond // 1000:03d}" if moment.microsecond else "")
    if serial < 1 and (clock_only or not since_1904):  # day 0 of a workbook that counts from 1904 is a real day
        return clock
    return moment.date().isoformat() + ("" if clock == "00:00:00" else f" {clock}")


_AREA = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})(?::([A-Z]{1,3})([1-9][0-9]{0,6}))?")
_COLUMNS_MAX, _MERGED_MAX = 16_384, 100_000


@dataclass(frozen=True)
class _Book:
    shared: list[str]
    styles: list[str]
    since_1904: bool
    calculated: bool  # False: the program that wrote the file left a placeholder (0) where a formula has no value yet


def _cell(node: ET.Element, book: _Book) -> dict[str, Any] | None:
    kind, value, formula = node.get("t", "n"), node.findtext(f"{_S}v"), node.find(f"{_S}f")
    if kind == "inlineStr":
        inline = node.find(f"{_S}is")
        value = _plain(inline) if inline is not None else None
    elif kind == "s" and value is not None:
        try:
            value = book.shared[int(value)]
        except (ValueError, IndexError):
            raise ReadError("OFFICE_FILE_DAMAGED") from None
    if formula is not None and not value and kind != "str":
        value = None  # an empty <v> is what some programs write for "not calculated"; an empty text has the type str
    if formula is not None and not book.calculated:
        value = None
    if value is None and formula is None:
        return None
    result: dict[str, Any] = {"at": node.get("r", ""), "value": value, "type": {"n": "number", "b": "boolean", "e": "error"}
                              .get(kind, "text")}
    style = node.get("s", "0")
    shown = book.styles[int(style)] if kind == "n" and value and style.isdecimal() and int(style) < len(book.styles) else ""
    if shown == LENGTH:
        if (length := _length(str(value))) is not None:
            result["length"] = length
    elif kind == "d" or shown and (value := _date(str(value), book.since_1904, shown == CLOCK)) is not None:
        result["date"] = value
    return result if formula is None else {**result, "formula": formula.text or "(shared)"}


def _unseen(node: ET.Element, size: str) -> bool:
    try:
        return node.get("hidden") in _YES or float(node.get(size, "1")) == 0
    except ValueError:
        raise ReadError("OFFICE_FILE_DAMAGED") from None


def _hidden(content: ET.Element) -> dict[str, Any]:
    """The rows and the ranges of columns that a person does not see: hidden, filtered out, or without any height or width."""
    try:
        return {"hidden_rows": [int(row.get("r", "0")) for row in content.iter(f"{_S}row") if _unseen(row, "ht")],
                "hidden_columns": [(int(item.get("min", "0")), int(item.get("max", "0"))) for item in content.iter(f"{_S}col")
                                   if _unseen(item, "width")]}
    except ValueError:
        raise ReadError("OFFICE_FILE_DAMAGED") from None


def _merged(content: ET.Element) -> list[list[int]]:
    """[first row, first column, last row, last column] of every merged area. Only its first cell holds the value that a
    person sees across all of it."""
    areas = []
    for item in content.iter(f"{_S}mergeCell"):
        found = _AREA.fullmatch(item.get("ref", ""))
        if found is None:
            raise ReadError("OFFICE_FILE_DAMAGED")
        left, top, right, bottom = _column(found[1]), int(found[2]), _column(found[3] or found[1]), int(found[4] or found[2])
        if left > right or top > bottom or right > _COLUMNS_MAX:
            raise ReadError("OFFICE_FILE_DAMAGED")
        if (left, top) != (right, bottom):
            areas.append([top, left, bottom, right])
    if len(areas) > _MERGED_MAX:
        raise ReadError("FILES_INPUT_TOO_LARGE")
    return areas


def _column(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number


def _xlsx(package: _Package, part: str) -> dict[str, Any]:
    targets, sheets, root = package.targets(part), [], package.xml(part)
    book = _Book(_shared(package, targets), _time_styles(package, targets), any(
        item.get("date1904") in _YES for item in root.iter(f"{_S}workbookPr")), not any(
        item.get("fullCalcOnLoad") in _YES or item.get("calcCompleted") in ("0", "false") for item in root.iter(f"{_S}calcPr")))
    names = [sheet.get("name", "").casefold() for sheet in root.iter(f"{_S}sheet")]
    if len(set(names)) != len(names):  # which of the two a person means can not be said
        raise ReadError("OFFICE_FILE_DAMAGED")
    for sheet in root.iter(f"{_S}sheet"):
        name = targets.get(str(sheet.get(f"{_R}id")))
        if name is None:
            raise ReadError("OFFICE_FILE_DAMAGED")
        content = package.xml(name)
        cells = [cell for node in content.iter(f"{_S}c") if (cell := _cell(node, book)) is not None]
        if len({cell["at"] for cell in cells}) != len(cells):
            raise ReadError("OFFICE_FILE_DAMAGED")
        sheets.append({"sheet": sheet.get("name", ""), "hidden": sheet.get("state", "visible") != "visible", "cells": cells,
                       "merged": _merged(content), **_hidden(content)})
    return {"format": "xlsx", "sheets": sheets, "notes": ["values are as last saved by the spreadsheet program",
                                                           "dates and lengths of time are serial numbers; what a person "
                                                           "sees is given as date or length"]}


# -- CSV -----------------------------------------------------------------------------------------------------------
def _csv(data: bytes) -> dict[str, Any]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # guessing (for example Big5) could silently produce wrong characters
        raise ReadError("TABLE_ENCODING_UNSUPPORTED") from None
    if "\0" in text:
        raise ReadError("TABLE_ENCODING_UNSUPPORTED")
    delimiter, certain = separator_of(text)
    try:
        rows = separated(text, delimiter)
    except csv.Error:
        raise ReadError("OFFICE_FILE_DAMAGED") from None
    return {"format": "csv", "delimiter": delimiter, "delimiter_certain": certain, "rows": rows, "not_read": []}
