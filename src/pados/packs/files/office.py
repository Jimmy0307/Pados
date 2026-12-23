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
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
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
            result = reader(package, part)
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
    return {"format": "docx", "blocks": blocks}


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
    targets, blocks, noted = package.targets(part), [], set()
    for number, slide in enumerate(package.xml(part).iter(f"{_P}sldId"), start=1):
        name = targets.get(str(slide.get(f"{_R}id")))
        if name is None:
            raise ReadError("OFFICE_FILE_DAMAGED")
        root = package.xml(name)
        title, text = _slide(root)
        pages = [target for target in package.targets(name).values() if "/notesSlides/" in f"/{target}"]
        noted.update(pages)
        blocks.append({"at": f"slide {number}", "text": text, "title": title, "hidden": root.get("show") in ("0", "false"),
                       "notes": "\n".join(notes for page in pages if (notes := _slide(package.xml(page))[1]))})
    all_notes = {item for item in package.names if "/notesSlides/" in f"/{item}" and not item.endswith(".rels")}
    return {"format": "pptx", "blocks": blocks, "read": ["speaker_notes"] if all_notes <= noted else []}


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
