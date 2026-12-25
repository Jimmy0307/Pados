# SPDX-License-Identifier: AGPL-3.0-only
"""One staged file to units with anchors. Every parser runs in a contained process, never in the server.

PDF goes through the existing corpus parser and its worker; images and scanned PDF pages go through the OCR tool of
``tools``, and say plainly when no engine is installed; every other format goes through ``_document_worker``. The
bytes are data: nothing in them is executed, fetched or evaluated.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from pados.corpus.ingestion import normalize_text
from pados.corpus.pdf import failure_code, parse_pdf_bytes
from pados.execution import linux_boundary
from pados.execution.bounded_process import (
    BoundedRunError,
    ProcessBudget,
    RunFailure,
    limits_token,
    minimal_environment,
    run_bounded,
)
from pados.execution.private_desktop import desktop_refused
from pados.execution.rlimit_exec import runs_as_administrator
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import DXF, Format
from pados.project_knowledge.page_notes import FONTS_MISSING, NO_TEXT, page_note
from pados.project_knowledge.parsers import MAX_UNITS
from pados.project_knowledge.tools import OcrReader, OcrSettings, PageText, ToolError, load_tools
from pados.project_knowledge.units import Unit
from pados.work_kinds.cells import Cell, cells_source, checked_cells, checked_merged, checked_text, text_source
from pados.work_kinds.records import checked_record

# 3: merged cells, lengths of time, times of day in a workbook that counts from 1904
PARSER_VERSION = "pados-knowledge-3"
# The number of the record that the drawing reader makes (``pados.drawing/v3``). A drawing has a version of its own, so that a
# new record asks nobody to import the tables and texts again whose reading stayed the same.
DRAWING_PARSER_VERSION = "pados-drawing-3"
PDF_PARSER_VERSION = "pypdf"  # the operator import writes the same value: the two are not told apart by it
MIB = 1024 * 1024
BUDGET = ProcessBudget(wall_seconds=60.0, cpu_seconds=30, memory_bytes=1024 * MIB, max_input_bytes=50 * MIB,
                       max_stdout_bytes=64 * MIB)
MAX_OCR_PAGES = 200
WORKER_MODULE = "pados.project_knowledge._document_worker"
# Called before each page that is recognized, with the pages done and all pages. It ends the reading by raising.
Look = Callable[[int, int], None]
_EXIT_BUDGET = 3
_SLOTS = threading.BoundedSemaphore(2)
_QUEUE_SECONDS = 30.0
_RUN_CODES = {RunFailure.TIMEOUT: "KNOWLEDGE_PARSE_TIMEOUT", RunFailure.STDOUT_LIMIT: "KNOWLEDGE_EXPANSION_LIMIT",
              RunFailure.DISK_FULL: "KNOWLEDGE_DISK_FULL",
              RunFailure.ISOLATION_UNAVAILABLE: "KNOWLEDGE_ISOLATION_UNAVAILABLE",
              RunFailure.EXECUTABLE_INVALID: "KNOWLEDGE_ISOLATION_UNAVAILABLE",
              RunFailure.START_FAILED: "KNOWLEDGE_ISOLATION_UNAVAILABLE"}
_PDF_CODES = {"PDF_PARSE_TIMEOUT": "KNOWLEDGE_PARSE_TIMEOUT", "PDF_PARSE_CPU_EXCEEDED": "KNOWLEDGE_PARSE_RESOURCE_LIMIT",
              "PDF_PARSE_MEMORY_EXCEEDED": "KNOWLEDGE_PARSE_RESOURCE_LIMIT", "PDF_PARSE_BUSY": "KNOWLEDGE_PARSE_BUSY",
              "PDF_PARSE_OUTPUT_EXCEEDED": "KNOWLEDGE_EXPANSION_LIMIT", "PDF_PARSE_DISK_FULL": "KNOWLEDGE_DISK_FULL",
              "PDF_SOURCE_TOO_LARGE": "KNOWLEDGE_FILE_TOO_LARGE",
              "PDF_ISOLATION_UNAVAILABLE": "KNOWLEDGE_ISOLATION_UNAVAILABLE"}


@dataclass(frozen=True)
class Extraction:
    units: tuple[Unit, ...]
    parser_version: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def _refused(code: str) -> KnowledgeError:
    """No file is read by a process with administrator rights. Then the person must hear that, and not that something did not start."""
    if code in {"KNOWLEDGE_ISOLATION_UNAVAILABLE", "OCR_FAILED"} and runs_as_administrator():
        return KnowledgeError("KNOWLEDGE_RUNS_AS_ADMINISTRATOR")
    if code == "KNOWLEDGE_ISOLATION_UNAVAILABLE" and desktop_refused():
        return KnowledgeError("KNOWLEDGE_DESKTOP_UNAVAILABLE")
    if code == "KNOWLEDGE_ISOLATION_UNAVAILABLE" and linux_boundary.missing():
        return KnowledgeError("KNOWLEDGE_LINUX_BOUNDARY_MISSING")
    return KnowledgeError(code)


def _worker_reply(item: Format, data: bytes) -> dict[str, Any]:
    command = [sys.executable, "-I", "-B", "-m", WORKER_MODULE, limits_token(BUDGET)]
    if not _SLOTS.acquire(timeout=_QUEUE_SECONDS):
        raise KnowledgeError("KNOWLEDGE_PARSE_BUSY")
    try:
        run = run_bounded(command, stdin=item.kind.encode("ascii") + b"\n" + data, env=minimal_environment(),
                          budget=BUDGET, self_limiting=True, confined=True)
    except BoundedRunError as exc:
        raise _refused(_RUN_CODES.get(exc.reason, "KNOWLEDGE_PARSE_RESOURCE_LIMIT")) from None
    finally:
        _SLOTS.release()
    if run.returncode != 0:
        raise KnowledgeError("KNOWLEDGE_PARSE_RESOURCE_LIMIT" if run.returncode == _EXIT_BUDGET
                             else "KNOWLEDGE_PROCESSING_FAILED")
    try:
        reply = json.loads(run.stdout.decode("ascii"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED") from None
    if not isinstance(reply, dict):
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
    if "code" in reply:
        raise KnowledgeError(reply["code"] if isinstance(reply["code"], str) else "KNOWLEDGE_PROCESSING_FAILED")
    return reply


def _source(kind: Any, value: Any) -> Any:
    """What the worker says a tool can read exactly (``units.Unit.source``), in one of its shapes or None."""
    if value is None or kind == "lines" and isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10**8:
        return value
    try:
        if kind == "drawing":
            return checked_record(value, _storable)
        if kind == "cells" and isinstance(value, dict) and "lines" in value:
            lines, separator, certain = checked_text(value)
            return text_source(_storable(lines), separator, certain)
        rows, merged = checked_cells(value if kind == "cells" else None), checked_merged(value)
    except ValueError:
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED") from None
    clean = [(number, tuple((column, Cell(_storable(cell.text), cell.kind)) for column, cell in cells)) for number, cells in rows]
    return cells_source(clean, merged)


def _units(rows: Any) -> tuple[Unit, ...]:
    """The worker parsed hostile input, so its answer is checked like any other input."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_UNITS:
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
    units = []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 4 or not isinstance(row[0], dict) or not isinstance(row[2], str)
                or not (row[1] is None or isinstance(row[1], str))):
            raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
        units.append(Unit(row[0], row[2], row[1], _source(row[0].get("kind"), row[3])))
    return tuple(units)


def parser_version(media_type: str) -> str:
    """What the reader of this format writes today. Cells, lines and records of another version are not given to a tool."""
    return DRAWING_PARSER_VERSION if media_type == DXF else PARSER_VERSION


def _document(item: Format, data: bytes) -> Extraction:
    reply = _worker_reply(item, data)
    title, warnings = reply.get("title"), reply.get("warnings", [])
    if not isinstance(warnings, list) or not all(isinstance(code, str) for code in warnings):
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
    return Extraction(_units(reply.get("units")), parser_version(item.media_type), title if isinstance(title, str) else None,
                      warnings=tuple(code[:100] for code in warnings[:50]))


def _ocr_units(pages: tuple[PageText, ...]) -> tuple[Unit, ...]:
    return tuple(Unit({"kind": "page", "page": page.page, "source": "ocr"}, page.text.strip()) for page in pages if page.text.strip())


def _recognized(ocr: OcrSettings, read: Callable[[OcrReader], tuple[PageText, ...]], count: int | None = None) -> Extraction:
    """``count``: the pages of a PDF; a picture is not called a page."""
    try:
        pages = read(load_tools().ocr)
    except ToolError as exc:
        raise _refused(exc.code) from None
    units = _ocr_units(pages)
    read_pages = {unit.anchor["page"] for unit in units}
    empty = [page for page in range(1, (count or 0) + 1) if page not in read_pages]
    fonts = sorted(page.page for page in pages if page.fonts_missing and page.page in empty)
    if not units:
        raise KnowledgeError("KNOWLEDGE_NO_TEXT" if count is None else "KNOWLEDGE_PAGE_FONTS_MISSING" if fonts else "KNOWLEDGE_PAGES_EMPTY")
    return Extraction(units, f"tesseract-{ocr.engine_version}",
                      warnings=("TEXT_FROM_OCR", *page_note(NO_TEXT, empty), *page_note(FONTS_MISSING, fonts)))


def _image(data: bytes, ocr: OcrSettings) -> Extraction:
    return _recognized(ocr, lambda reader: reader.image(data, ocr))


def _scanned_pdf(data: bytes, pages: int, ocr: OcrSettings, look: Look) -> Extraction:
    """The limit of time is looked at before each page, so the last one may still take its own few minutes."""
    if reason := ocr.refusal():
        raise KnowledgeError(reason)
    if not 1 <= pages <= MAX_OCR_PAGES:
        raise KnowledgeError("KNOWLEDGE_EXPANSION_LIMIT")
    deadline = time.monotonic() + ocr.max_seconds

    def before(page: int) -> None:
        if time.monotonic() >= deadline:
            raise KnowledgeError("KNOWLEDGE_OCR_TOO_LONG")
        look(page - 1, pages)

    return _recognized(ocr, lambda reader: reader.pdf_pages(data, range(1, pages + 1), ocr, before), pages)


def _pdf(data: bytes, ocr: OcrSettings, look: Look) -> Extraction:
    parsed = parse_pdf_bytes(data)
    if code := failure_code(parsed):
        raise _refused(_PDF_CODES.get(code, "KNOWLEDGE_FILE_MALFORMED"))
    if parsed.extraction_status == "UNSUPPORTED":
        raise KnowledgeError("KNOWLEDGE_PDF_ENCRYPTED")
    if parsed.extraction_status == "OCR_REQUIRED":
        return _scanned_pdf(data, len(parsed.pages), ocr, look)
    empty = [page.page_number for page in parsed.pages if not page.normalized_text]
    units = tuple(Unit({"kind": "page", "page": page.page_number}, page.text, page.section) for page in parsed.pages)
    return Extraction(units, PDF_PARSER_VERSION, normalize_text(parsed.title or "")[:500] or None,
                      tuple(parsed.authors), page_note(NO_TEXT, empty))


def _storable(value: str) -> str:
    """A NUL or a lone surrogate is legal in a PDF or in JSON escapes, and impossible in PostgreSQL text."""
    return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


def _storable_unit(unit: Unit) -> Unit:
    anchor = {key: _storable(value) if isinstance(value, str) else value for key, value in unit.anchor.items()}
    return Unit(anchor, _storable(unit.text), _storable(unit.section)[:1000] if unit.section else None, unit.source)


def extract(item: Format, data: bytes, ocr: OcrSettings, look: Look = lambda _done, _all: None) -> Extraction:
    if item.kind == "pdf":
        found = _pdf(data, ocr, look)
    else:
        found = _image(data, ocr) if item.needs_ocr else _document(item, data)
    return replace(found, units=tuple(_storable_unit(unit) for unit in found.units),
                   title=_storable(found.title)[:500] if found.title else None,
                   authors=tuple(_storable(author)[:200] for author in found.authors))
