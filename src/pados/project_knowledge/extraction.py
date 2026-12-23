# SPDX-License-Identifier: AGPL-3.0-only
"""One staged file to units with anchors. Every parser runs in a contained process, never in the server.

PDF goes through the existing corpus parser and its worker; images and scanned PDF pages go through the OCR pack's
Tesseract adapter functions, and say plainly when no engine is installed; every other format goes through
``_document_worker``. The bytes are data: nothing in them is executed, fetched or evaluated.
"""
from __future__ import annotations

import json
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pados.capability.adapter import CapabilityAdapterError
from pados.corpus.ingestion import normalize_text
from pados.corpus.pdf import failure_code, parse_pdf_bytes
from pados.packs.ocr._isolated import (
    BoundedRunError,
    ProcessBudget,
    RunFailure,
    limits_token,
    minimal_environment,
    run_bounded,
)
from pados.packs.ocr._rlimit_exec import executable_refusal
from pados.packs.ocr.contracts import OcrContractError
from pados.packs.ocr.engines import (
    TesseractConfig,
    parse_tesseract_tsv,
    tesseract_argv,
    tesseract_environment,
)
from pados.packs.ocr.normalize import EngineResult
from pados.packs.ocr.raster import ocr_pdf_pages
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import Format
from pados.project_knowledge.parsers import MAX_UNITS
from pados.project_knowledge.units import Unit

PARSER_VERSION = "pados-knowledge-1"
PDF_PARSER_VERSION = "pypdf"  # the operator import writes the same value: the two are not told apart by it
MIB = 1024 * 1024
BUDGET = ProcessBudget(wall_seconds=60.0, cpu_seconds=30, memory_bytes=1024 * MIB, max_input_bytes=50 * MIB,
                       max_stdout_bytes=64 * MIB)
MAX_OCR_PAGES = 200
WORKER_MODULE = "pados.project_knowledge._document_worker"
_EXIT_BUDGET = 3
_SLOTS = threading.BoundedSemaphore(2)
_QUEUE_SECONDS = 30.0
_RUN_CODES = {RunFailure.TIMEOUT: "KNOWLEDGE_PARSE_TIMEOUT", RunFailure.STDOUT_LIMIT: "KNOWLEDGE_EXPANSION_LIMIT",
              RunFailure.ISOLATION_UNAVAILABLE: "KNOWLEDGE_ISOLATION_UNAVAILABLE",
              RunFailure.EXECUTABLE_INVALID: "KNOWLEDGE_ISOLATION_UNAVAILABLE",
              RunFailure.START_FAILED: "KNOWLEDGE_ISOLATION_UNAVAILABLE"}
_PDF_CODES = {"PDF_PARSE_TIMEOUT": "KNOWLEDGE_PARSE_TIMEOUT", "PDF_PARSE_CPU_EXCEEDED": "KNOWLEDGE_PARSE_RESOURCE_LIMIT",
              "PDF_PARSE_MEMORY_EXCEEDED": "KNOWLEDGE_PARSE_RESOURCE_LIMIT", "PDF_PARSE_BUSY": "KNOWLEDGE_PARSE_BUSY",
              "PDF_PARSE_OUTPUT_EXCEEDED": "KNOWLEDGE_EXPANSION_LIMIT", "PDF_SOURCE_TOO_LARGE": "KNOWLEDGE_FILE_TOO_LARGE",
              "PDF_ISOLATION_UNAVAILABLE": "KNOWLEDGE_ISOLATION_UNAVAILABLE"}


@dataclass(frozen=True)
class Extraction:
    units: tuple[Unit, ...]
    parser_version: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class OcrSettings:
    """The operator's OCR choice. ``executable`` is empty when no engine is configured."""

    executable: str = ""
    engine_version: str = "n/a"
    tessdata_dir: str = ""
    languages: tuple[str, ...] = ("eng",)

    def config(self) -> TesseractConfig | None:
        if not self.executable:
            return None
        try:
            config = TesseractConfig(Path(self.executable), self.engine_version,
                                     Path(self.tessdata_dir) if self.tessdata_dir else None)
        except ValueError:
            return None
        return config if executable_refusal(str(config.executable)) is None else None

    @property
    def state(self) -> str:
        return "CONFIGURED" if self.config() is not None else "OCR_ENGINE_NOT_INSTALLED"


def _worker_reply(item: Format, data: bytes) -> dict[str, Any]:
    command = [sys.executable, "-I", "-B", "-m", WORKER_MODULE, limits_token(BUDGET)]
    if not _SLOTS.acquire(timeout=_QUEUE_SECONDS):
        raise KnowledgeError("KNOWLEDGE_PARSE_BUSY")
    try:
        run = run_bounded(command, stdin=item.kind.encode("ascii") + b"\n" + data, env=minimal_environment(),
                          budget=BUDGET, self_limiting=True)
    except BoundedRunError as exc:
        raise KnowledgeError(_RUN_CODES.get(exc.reason, "KNOWLEDGE_PARSE_RESOURCE_LIMIT")) from None
    finally:
        _SLOTS.release()
    if run.returncode != 0:
        raise KnowledgeError("KNOWLEDGE_PARSE_RESOURCE_LIMIT" if run.returncode == _EXIT_BUDGET
                             else "KNOWLEDGE_PROCESSING_FAILED")
    try:
        reply = json.loads(run.stdout.decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED") from None
    if not isinstance(reply, dict):
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
    if "code" in reply:
        raise KnowledgeError(str(reply["code"]))
    return reply


def _units(rows: Any) -> tuple[Unit, ...]:
    """The worker parsed hostile input, so its answer is checked like any other input."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_UNITS:
        raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
    units = []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 3 or not isinstance(row[0], dict) or not isinstance(row[2], str)
                or not (row[1] is None or isinstance(row[1], str))):
            raise KnowledgeError("KNOWLEDGE_PROCESSING_FAILED")
        units.append(Unit(row[0], row[2], row[1]))
    return tuple(units)


def _document(item: Format, data: bytes) -> Extraction:
    reply = _worker_reply(item, data)
    title = reply.get("title")
    return Extraction(_units(reply.get("units")), PARSER_VERSION, title if isinstance(title, str) else None,
                      warnings=tuple(str(code)[:100] for code in reply.get("warnings", [])[:50]))


def _ocr_units(result: EngineResult) -> tuple[Unit, ...]:
    units = []
    for page in result.pages:
        text = "\n".join(line.text for line in page.lines).strip()
        if text:
            units.append(Unit({"kind": "page", "page": page.page_number, "source": "ocr"}, text))
    if not units:
        raise KnowledgeError("KNOWLEDGE_NO_TEXT")
    return tuple(units)


def _image(data: bytes, ocr: OcrSettings) -> Extraction:
    config = ocr.config()
    if config is None:
        raise KnowledgeError("OCR_ENGINE_NOT_INSTALLED")
    try:
        run = run_bounded(tesseract_argv(config, ocr.languages), stdin=data, env=tesseract_environment(),
                          budget=config.budget)
        if run.returncode != 0:
            raise KnowledgeError("OCR_FAILED")
        result = parse_tesseract_tsv(run.stdout.decode("utf-8", errors="replace"))
    except (BoundedRunError, CapabilityAdapterError, OcrContractError):
        raise KnowledgeError("OCR_FAILED") from None
    return Extraction(_ocr_units(result), f"tesseract-{config.engine_version}", warnings=("TEXT_FROM_OCR",))


def _scanned_pdf(data: bytes, pages: int, ocr: OcrSettings) -> Extraction:
    config = ocr.config()
    if config is None:
        raise KnowledgeError("OCR_ENGINE_NOT_INSTALLED")
    if not 1 <= pages <= MAX_OCR_PAGES:
        raise KnowledgeError("KNOWLEDGE_EXPANSION_LIMIT")
    try:
        result = ocr_pdf_pages(data, range(1, pages + 1), config, languages=ocr.languages)
    except CapabilityAdapterError as exc:
        missing = exc.code == "RASTER_ENGINE_NOT_INSTALLED"
        raise KnowledgeError("OCR_RASTER_ENGINE_NOT_INSTALLED" if missing else "OCR_FAILED") from None
    except OcrContractError:
        raise KnowledgeError("OCR_FAILED") from None
    return Extraction(_ocr_units(result), f"tesseract-{config.engine_version}", warnings=("TEXT_FROM_OCR",))


def _pdf(data: bytes, ocr: OcrSettings) -> Extraction:
    parsed = parse_pdf_bytes(data)
    if code := failure_code(parsed):
        raise KnowledgeError(_PDF_CODES.get(code, "KNOWLEDGE_FILE_MALFORMED"))
    if parsed.extraction_status == "UNSUPPORTED":
        raise KnowledgeError("KNOWLEDGE_PDF_ENCRYPTED")
    if parsed.extraction_status == "OCR_REQUIRED":
        return _scanned_pdf(data, len(parsed.pages), ocr)
    empty = sum(1 for page in parsed.pages if not page.normalized_text)
    units = tuple(Unit({"kind": "page", "page": page.page_number}, page.text, page.section) for page in parsed.pages)
    return Extraction(units, PDF_PARSER_VERSION, normalize_text(parsed.title or "")[:500] or None,
                      tuple(parsed.authors), (f"PAGES_WITHOUT_TEXT:{empty}",) if empty else ())


def _storable(value: str) -> str:
    """A NUL or a lone surrogate is legal in a PDF or in JSON escapes, and impossible in PostgreSQL text."""
    return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


def _storable_unit(unit: Unit) -> Unit:
    anchor = {key: _storable(value) if isinstance(value, str) else value for key, value in unit.anchor.items()}
    return Unit(anchor, _storable(unit.text), _storable(unit.section)[:1000] if unit.section else None)


def extract(item: Format, data: bytes, ocr: OcrSettings) -> Extraction:
    if item.kind == "pdf":
        found = _pdf(data, ocr)
    else:
        found = _image(data, ocr) if item.needs_ocr else _document(item, data)
    return replace(found, units=tuple(_storable_unit(unit) for unit in found.units),
                   title=_storable(found.title)[:500] if found.title else None,
                   authors=tuple(_storable(author)[:200] for author in found.authors))
