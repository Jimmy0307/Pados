# SPDX-License-Identifier: AGPL-3.0-only
"""File bytes to units, for every format that is neither PDF nor image. Runs only in the contained worker.

Standard library and the Office and drawing readers of ``tools`` only. Nothing is executed or fetched: HTML scripts, styles and remote
references are dropped, macros and embedded objects are never opened (they are listed as not read), and a formula is
shown with the value the spreadsheet program saved last, never evaluated.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from typing import Any

from pados.project_knowledge.tools import PORT_CODES, KnowledgeTools, ToolError, load_tools
from pados.project_knowledge.units import Piece, Unit, group
from pados.work_kinds.cells import (
    BOOLEAN,
    DATE,
    ERROR,
    LENGTH,
    NUMBER,
    TEXT,
    UNSAVED,
    Cell,
    cells_source,
    separated_lines,
    text_source,
)

MAX_UNITS = 20_000
MAX_TEXT_CHARS = 24_000_000
MAX_SOURCE_CHARS = 4_000_000  # no tool takes a longer document, so its cells are not kept a second time
MAX_JSON_DEPTH = 100
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_WORD_HEADING = re.compile(r"^(?:heading|標題)\s*([1-9])$", re.IGNORECASE)
_BOOLEANS = {"1": "TRUE", "true": "TRUE", "0": "FALSE", "false": "FALSE"}
_ESCAPED = re.compile(r"_x([0-9A-Fa-f]{4})_")
_READ_CODES = {"FILES_INPUT_TOO_LARGE": "KNOWLEDGE_EXPANSION_LIMIT", "OFFICE_XML_REFUSED": "KNOWLEDGE_XML_REFUSED",
               "TABLE_ENCODING_UNSUPPORTED": "KNOWLEDGE_ENCODING_UNSUPPORTED",
               "OFFICE_FORMAT_UNSUPPORTED": "KNOWLEDGE_FILE_MALFORMED",
               "OFFICE_FILE_DAMAGED": "KNOWLEDGE_FILE_MALFORMED",
               "DRAWING_TOO_LARGE": "KNOWLEDGE_EXPANSION_LIMIT", "DRAWING_TOO_COMPLEX": "KNOWLEDGE_DRAWING_TOO_COMPLEX",
               "DRAWING_FORMAT_NOT_READ": "KNOWLEDGE_CONTENT_MISMATCH"}


class ParseRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Parsed:
    units: list[Unit]
    title: str | None = None
    warnings: list[str] = field(default_factory=list)


def decode(data: bytes) -> str:
    """UTF-8, or UTF-16 when a byte order mark says so. A guess (for example Big5) could silently corrupt text."""
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        raise ParseRefused("KNOWLEDGE_ENCODING_UNSUPPORTED") from None
    if "\0" in text:
        raise ParseRefused("KNOWLEDGE_ENCODING_UNSUPPORTED")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _line_units(pieces: Iterator[Piece], every_line: bool = False) -> list[Unit]:
    """``every_line``: the pieces are all lines of the file, so the lines can be put back exactly."""
    units = []
    for block in group(pieces):
        whole = "\n".join(piece.text for piece in block)
        text = whole.strip("\n")
        if text.strip():
            anchor: dict[str, Any] = {"kind": "lines", "line_start": block[0].position, "line_end": block[-1].position}
            if block[0].section:
                anchor["heading"] = block[0].section
            before = len(whole) - len(whole.lstrip("\n"))
            units.append(Unit(anchor, text, block[0].section, before if every_line else None))
    return units


def parse_text(data: bytes) -> Parsed:
    lines = enumerate(decode(data).split("\n"), start=1)
    return Parsed(_line_units((Piece(number, line) for number, line in lines), every_line=True))


class _Outline:
    """The current heading path, for example ``Method > Data``."""

    def __init__(self) -> None:
        self._path: list[tuple[int, str]] = []

    def enter(self, level: int, title: str) -> str:
        self._path = [*(item for item in self._path if item[0] < level), (level, " ".join(title.split())[:200])]
        return self.path

    @property
    def path(self) -> str:
        return " > ".join(title for _, title in self._path)


def parse_markdown(data: bytes) -> Parsed:
    outline, titles = _Outline(), []

    def pieces() -> Iterator[Piece]:
        fence = ""
        for number, line in enumerate(decode(data).split("\n"), start=1):
            mark = _FENCE.match(line)
            if mark and (not fence or (mark[1][0] == fence[0] and len(mark[1]) >= len(fence))):
                fence = "" if fence else mark[1]
            heading = None if fence or mark else _HEADING.match(line)
            if heading:
                outline.enter(len(heading[1]), heading[2])
                titles.append(heading[2])
            yield Piece(number, line, outline.path or None, starts_unit=heading is not None)

    return Parsed(_line_units(pieces(), every_line=True), titles[0] if titles else None)


class _Html(HTMLParser):
    """Visible text with its line in the source file. Attributes are never read, so no address can be fetched."""

    HIDDEN = frozenset({"script", "style", "template", "noscript", "iframe", "object", "svg", "math", "head"})
    BREAKS = frozenset({"p", "div", "br", "li", "tr", "table", "section", "article", "ul", "ol", "pre", "blockquote",
                        "h1", "h2", "h3", "h4", "h5", "h6", "header", "footer", "main", "dt", "dd", "hr", "caption"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pieces: list[Piece] = []
        self.title = ""
        self._hidden: list[str] = []
        self._outline, self._heading, self._in_title = _Outline(), 0, False
        self._line, self._buffer = 1, ""

    def _flush(self, *, heading: int = 0) -> None:
        text = " ".join(self._buffer.split())
        self._buffer = ""
        if not text:
            return
        if heading:
            self._outline.enter(heading, text)
        self.pieces.append(Piece(self._line, text, self._outline.path or None, starts_unit=heading > 0))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "body":
            self._hidden = []  # an unclosed <head> must not hide the document
        elif tag in self.HIDDEN:
            self._flush()
            self._hidden.append(tag)
        elif tag in self.BREAKS:
            self._flush(heading=self._heading)
            self._heading = int(tag[1]) if re.fullmatch(r"h[1-6]", tag) else 0

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.BREAKS:
            self._flush(heading=self._heading)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._hidden:
            del self._hidden[self._hidden.index(tag):]
        elif tag in self.BREAKS:
            self._flush(heading=self._heading)
            self._heading = 0
        elif tag in ("td", "th"):
            self._buffer += " | "

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title = (self.title + data)[:500]
        elif not self._hidden:
            if not self._buffer.strip():
                self._line = self.getpos()[0] + len(data[:len(data) - len(data.lstrip())].split("\n")) - 1
            self._buffer += data

    def close(self) -> None:
        super().close()
        self._flush(heading=self._heading)


def parse_html(data: bytes) -> Parsed:
    parser = _Html()
    parser.feed(decode(data))
    parser.close()
    return Parsed(_line_units(iter(parser.pieces)), " ".join(parser.title.split()) or None)


def _tool(read: Callable[[KnowledgeTools], dict[str, Any]]) -> dict[str, Any]:
    try:
        return read(load_tools())
    except ToolError as exc:
        code = exc.code if exc.code in PORT_CODES else _READ_CODES.get(exc.code, "KNOWLEDGE_FILE_MALFORMED")
    raise ParseRefused(code)


def _office(data: bytes, media_type: str) -> dict[str, Any]:
    return _tool(lambda tools: tools.office.read(data, media_type))


def parse_dxf(data: bytes) -> Parsed:
    result = _tool(lambda tools: tools.drawings.read(data))
    return Parsed([Unit(item["anchor"], item["text"], None, item["source"]) for item in result["passages"]], result["title"],
                  result["warnings"])


def _merged(count: int) -> list[str]:
    return [f"MERGED_CELLS_FOUND:{count}"] if count else []


def _not_read(result: dict[str, Any]) -> list[str]:
    return [f"NOT_READ:{name}" for name in result.get("not_read", [])]


def parse_docx(data: bytes) -> Parsed:
    result = _office(data, DOCX)
    if result["format"] != "docx":
        raise ParseRefused("KNOWLEDGE_CONTENT_MISMATCH")
    outline, titles = _Outline(), []

    def pieces() -> Iterator[Piece]:
        for block in result["blocks"]:
            number, style = int(str(block["at"]).split()[1]), str(block.get("style", ""))
            heading = _WORD_HEADING.match(style)
            text = block["text"] if "text" in block else "\n".join(" | ".join(row) for row in block["rows"])
            if heading or style.lower() == "title":
                titles.append(text)
            if heading:
                outline.enter(int(heading[1]), text)
            yield Piece(number, text, outline.path or None, starts_unit=heading is not None)

    units = []
    for block in group(pieces()):
        text = "\n".join(piece.text for piece in block)
        if text.strip():
            anchor = {"kind": "blocks", "block_start": block[0].position, "block_end": block[-1].position,
                      **({"heading": block[0].section} if block[0].section else {})}
            units.append(Unit(anchor, text, block[0].section))
    return Parsed(units, titles[0] if titles else None, [*_not_read(result), *_merged(result["merged"])])


def parse_pptx(data: bytes) -> Parsed:
    """One unit for a slide and one for its speaker notes, so that a quotation never mixes the two."""
    result = _office(data, PPTX)
    if result["format"] != "pptx":
        raise ParseRefused("KNOWLEDGE_CONTENT_MISMATCH")
    units, warnings = [], [*_not_read(result), *_merged(result["merged"])]
    for block in result["blocks"]:
        anchor, section = {"kind": "slide", "slide": int(str(block["at"]).split()[1])}, block["title"][:200] or None
        units += [Unit(anchor, block["text"], section)] if block["text"].strip() else []
        units += [Unit({**anchor, "part": "notes"}, block["notes"], section)] if block["notes"].strip() else []
        if block["hidden"]:
            warnings.append("HIDDEN_SLIDE_INCLUDED")
    title = next((block["title"] for block in result["blocks"] if block["title"]), None)
    return Parsed(units, title, sorted(set(warnings)))


def column_name(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    name, index = "", index + 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _column_index(name: str) -> int:
    value = 0
    for letter in name:
        value = value * 26 + ord(letter) - 64
    return value - 1


@dataclass(frozen=True)
class _Row:
    number: int
    first: int
    last: int
    text: str
    cells: tuple[tuple[int, Cell], ...] = ()
    lines: str = ""  # of a CSV file, as they are, with the rows without content before this one


def _cell_units(rows: Iterator[_Row], sheet: str | None, section: str | None,
                source: Callable[[list[_Row]], dict[str, Any]]) -> Iterator[Unit]:
    by_number: dict[int, _Row] = {}

    def pieces() -> Iterator[Piece]:
        for row in rows:
            by_number[row.number] = row
            yield Piece(row.number, row.text)

    for block in group(pieces()):
        members = [by_number[piece.position] for piece in block]
        first, last = min(row.first for row in members), max(row.last for row in members)
        area = f"{column_name(first)}{members[0].number}:{column_name(last)}{members[-1].number}"
        text = "\n".join(piece.text for piece in block)
        if text.strip():
            yield Unit({"kind": "cells", "range": area, **({"sheet": sheet} if sheet else {})}, text, section, source(members))


def _sheet_source(merged: list[list[int]]) -> Callable[[list[_Row]], dict[str, Any]]:
    """Each merged area goes with the first rows that reach it, and what is left with nothing below: no tool needs it."""
    left = sorted(merged, reverse=True)

    def source(rows: list[_Row]) -> dict[str, Any]:
        here = []
        while left and left[-1][0] <= rows[-1].number:
            here.append(left.pop())
        return cells_source([(row.number, row.cells) for row in rows], here)

    return source


def _sheet_cell(cell: dict[str, Any]) -> Cell:
    if cell["value"] is None:
        return Cell("", UNSAVED)
    if "date" in cell:
        return Cell(cell["date"], DATE)
    if "length" in cell:
        return Cell(cell["length"], LENGTH)
    kind, value = {"number": NUMBER, "boolean": BOOLEAN, "error": ERROR}.get(cell["type"], TEXT), str(cell["value"])
    if kind == BOOLEAN:
        if value.strip() not in _BOOLEANS:
            raise ParseRefused("KNOWLEDGE_FILE_MALFORMED")
        return Cell(_BOOLEANS[value.strip()], BOOLEAN)
    # Excel writes a character that XML can not hold, and an underscore that looks like one, as _x000D_
    return Cell(_ESCAPED.sub(lambda match: chr(int(match[1], 16)), value) if kind == TEXT else value.strip(), kind)


def _sheet_rows(cells: list[dict[str, Any]]) -> Iterator[_Row]:
    rows: dict[int, list[tuple[int, str, Cell]]] = {}
    for cell in cells:
        at = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", str(cell["at"]))
        if at is None:
            raise ParseRefused("KNOWLEDGE_FILE_MALFORMED")
        value = cell.get("length", cell["value"]) if cell["value"] is not None else "(formula without a saved value)"
        if str(value).strip():
            rows.setdefault(int(at[2]), []).append((_column_index(at[1]), str(value), _sheet_cell(cell)))
    for number in sorted(rows):
        row = sorted(rows[number], key=lambda item: item[0])
        yield _Row(number, row[0][0], row[-1][0],
                   " | ".join(f"{column_name(column)}{number}: {value}" for column, value, _ in row),
                   tuple((column + 1, cell) for column, _, cell in row))


def parse_xlsx(data: bytes) -> Parsed:
    result = _office(data, XLSX)
    if result["format"] != "xlsx":
        raise ParseRefused("KNOWLEDGE_CONTENT_MISMATCH")
    units: list[Unit] = []
    warnings = _not_read(result)
    for sheet in result["sheets"]:
        units.extend(_cell_units(_sheet_rows(sheet["cells"]), sheet["sheet"], sheet["sheet"], _sheet_source(sheet["merged"])))
        if sheet["hidden"]:
            warnings.append("HIDDEN_SHEET_INCLUDED")
    if any("formula" in cell for sheet in result["sheets"] for cell in sheet["cells"]):
        warnings.append("FORMULAS_NOT_EVALUATED")
    return Parsed(units, None, sorted({
        *warnings, *_unseen(result["sheets"]), *_merged(sum(len(sheet["merged"]) for sheet in result["sheets"]))}))


def _unseen(sheets: list[dict[str, Any]]) -> list[str]:
    """How many rows and columns with content a person does not see in the workbook. The import reads them all the same."""
    rows = columns = 0
    for sheet in sheets:
        places = [re.fullmatch(r"([A-Z]{1,3})([0-9]{1,7})", str(cell["at"])) for cell in sheet["cells"]]
        hidden = set(sheet["hidden_rows"])
        rows += len({int(at[2]) for at in places if at and int(at[2]) in hidden})
        columns += len({at[1] for at in places if at and any(
            first <= _column_index(at[1]) + 1 <= last for first, last in sheet["hidden_columns"])})
    return [f"{code}:{count}" for code, count in (("HIDDEN_ROWS_INCLUDED", rows), ("HIDDEN_COLUMNS_INCLUDED", columns)) if count]


def parse_csv(data: bytes) -> Parsed:
    result = _office(data, "text/csv")
    rows: list[list[str]] = result["rows"]
    raw = separated_lines(data.decode("utf-8-sig"), result["delimiter"])
    header = [name.strip() for name in rows[0]] if len(rows) > 1 else []

    def lines() -> Iterator[_Row]:
        before, last = "", max((number for number, row in enumerate(rows, start=1) if any(map(str.strip, row))), default=0)
        for number, row in enumerate(rows, start=1):
            named = number > 1 and len(row) == len(header) and all(header)
            cells = [f"{header[i]}: {value}" if named else value for i, value in enumerate(row)]
            before += raw[number - 1][1]
            if any(value.strip() for value in row):
                rest = "".join(text for _, text in raw[number:]) if number == last else ""
                yield _Row(number, 0, max(len(row) - 1, 0), " | ".join(cells), lines=before + rest)
                before = ""

    def source(members: list[_Row]) -> dict[str, Any]:
        return text_source("".join(row.lines for row in members), result["delimiter"], result["delimiter_certain"])

    return Parsed(list(_cell_units(lines(), None, None, source)))


def _json_path(path: tuple[str | int, ...]) -> str:
    parts = (f"[{key}]" if isinstance(key, int) else f".{key}" if re.fullmatch(r"[A-Za-z_]\w*", key)
             else f"[{json.dumps(key, ensure_ascii=False)}]" for key in path)
    return ("$" + "".join(parts))[:500]


def _json_leaves(value: Any, path: tuple[str | int, ...] = ()) -> Iterator[tuple[tuple[str | int, ...], str]]:
    if len(path) > MAX_JSON_DEPTH:
        raise ParseRefused("KNOWLEDGE_EXPANSION_LIMIT")
    if isinstance(value, dict | list) and value:
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _json_leaves(item, (*path, key))
    else:
        yield path, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _no_constant(_name: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


def parse_json(data: bytes) -> Parsed:
    try:
        document = json.loads(decode(data), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise ParseRefused("KNOWLEDGE_FILE_MALFORMED") from None
    paths: list[tuple[str | int, ...]] = []

    def pieces() -> Iterator[Piece]:
        for path, text in _json_leaves(document):
            paths.append(path)
            yield Piece(len(paths) - 1, f"{_json_path(path)}: {text}")

    units = []
    for block in group(pieces()):
        first, last = paths[block[0].position], paths[block[-1].position]
        shared = next((i for i, (a, b) in enumerate(zip(first, last, strict=False)) if a != b), min(len(first), len(last)))
        anchor = {"kind": "json", "path": _json_path(first[:shared] if len(block) > 1 else first),
                  "first": _json_path(first), "last": _json_path(last)}
        units.append(Unit(anchor, "\n".join(piece.text for piece in block)))
    return Parsed(units)


PARSERS: dict[str, Callable[[bytes], Parsed]] = {
    "text": parse_text, "markdown": parse_markdown, "html": parse_html, "docx": parse_docx, "pptx": parse_pptx,
    "xlsx": parse_xlsx, "csv": parse_csv, "json": parse_json, "dxf": parse_dxf}


def parse(kind: str, data: bytes) -> Parsed:
    try:
        parsed = PARSERS[kind](data)
    except RecursionError:
        raise ParseRefused("KNOWLEDGE_EXPANSION_LIMIT") from None
    size = sum(len(unit.text) for unit in parsed.units)
    if len(parsed.units) > MAX_UNITS or size > MAX_TEXT_CHARS:
        raise ParseRefused("KNOWLEDGE_EXPANSION_LIMIT")
    if not parsed.units:
        raise ParseRefused("KNOWLEDGE_NO_TEXT")
    kept = sum(len(unit.source["lines"]) for unit in parsed.units if isinstance(unit.source, dict) and "lines" in unit.source)
    if max(size, kept) > MAX_SOURCE_CHARS:
        return replace(parsed, units=[replace(unit, source=None) for unit in parsed.units])
    return parsed
