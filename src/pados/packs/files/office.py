# SPDX-License-Identifier: AGPL-3.0-only
"""Text and cells of .docx, .pptx, .xlsx and .csv files, each with a position a reader can go back to.

Only the standard library is used. Macros, links and embedded objects are never opened; parts that hold content this
reader does not return are listed in ``not_read``, so an incomplete result is never presented as complete.
"""
from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
from collections.abc import Iterator
from typing import Any
from xml.etree import ElementTree as ET

from pados.packs.files.errors import ReadError

MAX_PARTS = 10_000
MAX_PART_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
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

    def xml(self, name: str) -> ET.Element:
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
            return {**reader(package, part), "not_read": package.not_read()}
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
    return {"format": "docx", "blocks": blocks}


# -- PowerPoint ----------------------------------------------------------------------------------------------------
def _pptx(package: _Package, part: str) -> dict[str, Any]:
    targets, blocks = package.targets(part), []
    for number, slide in enumerate(package.xml(part).iter(f"{_P}sldId"), start=1):
        name = targets.get(str(slide.get(f"{_R}id")))
        if name is None:
            raise ReadError("OFFICE_FILE_DAMAGED")
        lines = ["".join(run.text or "" for run in paragraph.iter(f"{_A}t")) for paragraph in package.xml(name).iter(f"{_A}p")]
        blocks.append({"at": f"slide {number}", "text": "\n".join(line for line in lines if line)})
    return {"format": "pptx", "blocks": blocks}


# -- Excel ---------------------------------------------------------------------------------------------------------
def _shared(package: _Package, targets: dict[str, str]) -> list[str]:
    name = next((item for item in targets.values() if item.endswith("sharedStrings.xml")), None)
    if name is None or name not in package.names:
        return []
    return [_plain(item) for item in package.xml(name).findall(f"{_S}si")]


def _plain(item: ET.Element) -> str:
    """Text without the phonetic guides (``rPh``) that East Asian workbooks store next to it."""
    return "".join(node.text or "" for node in (*item.findall(f"{_S}t"), *item.findall(f"{_S}r/{_S}t")))


def _cell(node: ET.Element, shared: list[str]) -> dict[str, Any] | None:
    kind, value, formula = node.get("t", "n"), node.findtext(f"{_S}v"), node.find(f"{_S}f")
    if kind == "inlineStr":
        inline = node.find(f"{_S}is")
        value = _plain(inline) if inline is not None else None
    elif kind == "s" and value is not None:
        try:
            value = shared[int(value)]
        except (ValueError, IndexError):
            raise ReadError("OFFICE_FILE_DAMAGED") from None
    if value is None and formula is None:
        return None
    result: dict[str, Any] = {"at": node.get("r", ""), "value": value, "type": {"n": "number", "b": "boolean", "e": "error"}
                              .get(kind, "text")}
    return result if formula is None else {**result, "formula": formula.text or "(shared)"}


def _xlsx(package: _Package, part: str) -> dict[str, Any]:
    targets, sheets = package.targets(part), []
    shared = _shared(package, targets)
    for sheet in package.xml(part).iter(f"{_S}sheet"):
        name = targets.get(str(sheet.get(f"{_R}id")))
        if name is None:
            raise ReadError("OFFICE_FILE_DAMAGED")
        cells = [cell for node in package.xml(name).iter(f"{_S}c") if (cell := _cell(node, shared)) is not None]
        sheets.append({"sheet": sheet.get("name", ""), "hidden": sheet.get("state", "visible") != "visible", "cells": cells})
    return {"format": "xlsx", "sheets": sheets, "notes": ["values are as last saved by the spreadsheet program",
                                                           "dates are serial numbers; number formats are not applied"]}


# -- CSV -----------------------------------------------------------------------------------------------------------
def _csv(data: bytes) -> dict[str, Any]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # guessing (for example Big5) could silently produce wrong characters
        raise ReadError("TABLE_ENCODING_UNSUPPORTED") from None
    if "\0" in text:
        raise ReadError("TABLE_ENCODING_UNSUPPORTED")
    first = text.partition("\n")[0]
    delimiter = max((",", ";", "\t"), key=first.count)
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error:
        raise ReadError("OFFICE_FILE_DAMAGED") from None
    return {"format": "csv", "delimiter": delimiter, "rows": rows, "not_read": []}
