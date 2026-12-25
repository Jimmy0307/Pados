# SPDX-License-Identifier: AGPL-3.0-only
"""Scanned-PDF OCR: the knowledge import reads scanned pages with it. Tried on synthetic pages only (EXPERIMENTAL); no template uses it.

``render_page_png`` rasterizes one PDF page to an 8-bit grayscale PNG inside the OCR pack's existing isolated
child (``_raster_worker``: rlimits applied first, no thread or process, empty environment, bounded output), with
PDFium through ``pypdfium2``, which PADOS brings. ``ocr_pdf_pages`` then feeds each page image to the EXISTING Tesseract CLI
path (``run_tesseract``) and parses the TSV with the existing
``parse_tesseract_tsv``, producing one ``ocr.engine-result/v1`` for the selected pages.

Fail-closed exactly like every other isolated OCR path: for a
privileged process it raises ``OCR_ISOLATION_UNAVAILABLE`` and starts nothing. A missing or damaged ``pypdfium2`` is
``RASTER_ENGINE_NOT_INSTALLED``; a missing Tesseract is the caller's configuration (``TesseractConfig``).
"""
from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Callable, Sequence

from pados.capability.adapter import CapabilityAdapterError
from pados.execution.bounded_process import (
    BoundedRunError,
    ProcessBudget,
    RunFailure,
    limits_token,
    minimal_environment,
    run_bounded,
)
from pados.packs.ocr._isolated import OCR_DISK_FULL, OCR_ISOLATION_UNAVAILABLE, PDF_PARSE_BUDGET, isolation_unavailable_reason
from pados.packs.ocr._raster_worker import CODES as RASTER_CODES
from pados.packs.ocr.engines import TesseractConfig, parse_tesseract_tsv, run_tesseract
from pados.packs.ocr.normalize import EnginePage, EngineResult

RASTER_WORKER_MODULE = "pados.packs.ocr._raster_worker"
RASTER_BUDGET = dataclasses.replace(PDF_PARSE_BUDGET, wall_seconds=60.0, cpu_seconds=30)
FONTS_BUDGET = dataclasses.replace(PDF_PARSE_BUDGET, wall_seconds=20.0, cpu_seconds=10)
DEFAULT_DPI = 300
MAX_PIXELS = 40_000_000  # ~A4 at 600 dpi; the worker refuses larger pages before rendering
_NOT_THE_PAGE = {RunFailure.ISOLATION_UNAVAILABLE: OCR_ISOLATION_UNAVAILABLE, RunFailure.DISK_FULL: OCR_DISK_FULL}
_PNG = b"\x89PNG\r\n\x1a\n"


def _ask(pdf: bytes, request: dict[str, object], budget: ProcessBudget) -> tuple[dict[str, object], bytes]:
    """The reply of the isolated child, and what follows it; closed codes otherwise."""
    unavailable = isolation_unavailable_reason()
    if unavailable is not None:
        raise CapabilityAdapterError(unavailable)
    try:
        run = run_bounded([sys.executable, "-I", "-B", "-m", RASTER_WORKER_MODULE, limits_token(budget)],
                          stdin=json.dumps(request).encode("ascii") + b"\n" + pdf, env=minimal_environment(), budget=budget,
                          self_limiting=True, confined=True)
    except BoundedRunError as exc:
        raise CapabilityAdapterError(_NOT_THE_PAGE.get(exc.reason, "RASTER_FAILED")) from None
    if run.returncode != 0:
        raise CapabilityAdapterError("RASTER_FAILED")
    line, _, rest = run.stdout.partition(b"\n")
    try:
        reply = json.loads(line)
    except (ValueError, RecursionError):
        reply = None
    if not isinstance(reply, dict):
        raise CapabilityAdapterError("RASTER_FAILED")
    if reply.get("ok") is not True:
        code = reply.get("code")
        raise CapabilityAdapterError(code if isinstance(code, str) and code in RASTER_CODES else "RASTER_FAILED")
    return reply, rest


def render_page_png(pdf: bytes, page: int, *, dpi: int = DEFAULT_DPI, max_pixels: int = MAX_PIXELS,
                    budget: ProcessBudget = RASTER_BUDGET) -> tuple[int, int, bytes]:
    """(width, height, PNG bytes) of one page, rendered in the isolated child; closed codes otherwise."""
    reply, image = _ask(pdf, {"page": page, "dpi": dpi, "max_pixels": max_pixels}, budget)
    width, height = reply.get("width"), reply.get("height")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0
            and image.startswith(_PNG)):
        raise CapabilityAdapterError("RASTER_FAILED")
    return width, height, image


def page_fonts_missing(pdf: bytes, page: int) -> bool:
    """The page has text in a font that is neither in the file nor among those that the child can use. PDFium then draws another
    font, or nothing at all. A child of its own looks, so that this can never cost the picture; when it fails, the answer is no."""
    try:
        return _ask(pdf, {"page": page, "dpi": DEFAULT_DPI, "max_pixels": MAX_PIXELS, "fonts": True}, FONTS_BUDGET)[0].get("fonts_missing") is True
    except CapabilityAdapterError:
        return False


def ocr_pdf_pages(pdf: bytes, pages: Sequence[int], config: TesseractConfig, *,
                  languages: Sequence[str] = ("eng",), dpi: int = DEFAULT_DPI,
                  before_page: Callable[[int], None] = lambda _page: None,
                  fonts_missing: Callable[[int], None] | None = None) -> EngineResult:
    """Rasterize and recognize each page; one engine-result page per input page (closed codes on failure).

    ``before_page`` ends the work by raising: the caller's own limit for the document, or a cancellation.
    ``fonts_missing`` is called with a page that gave no text and of which ``page_fonts_missing`` is true."""
    results: list[EnginePage] = []
    for page in pages:
        before_page(page)
        _, _, image = render_page_png(pdf, page, dpi=dpi)
        try:
            run = run_tesseract(config, languages, image)
        except BoundedRunError as exc:
            raise CapabilityAdapterError(_NOT_THE_PAGE.get(exc.reason, "ENGINE_FAILED")) from None
        if run.returncode != 0:
            raise CapabilityAdapterError("ENGINE_FAILED")
        recognized = parse_tesseract_tsv(run.stdout.decode("utf-8", errors="replace"), page_number=page)
        results.extend(recognized.pages)
        if fonts_missing and not any(line.text.strip() for item in recognized.pages for line in item.lines) and page_fonts_missing(pdf, page):
            fonts_missing(page)
    return EngineResult(pages=tuple(results))
