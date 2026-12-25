# SPDX-License-Identifier: AGPL-3.0-only
"""Scanned-PDF OCR candidate: isolated PDFium rasterization feeding the existing Tesseract path.

* Where no child can be contained: refuses with OCR_ISOLATION_UNAVAILABLE and starts nothing.
* pypdfium2 is a part of PADOS, so its absence is a failure and not a skip (POSIX rlimits or a Windows Job Object): a page renders to a grayscale PNG of the expected size; an out-of-range page and a
  malformed PDF are closed codes; an oversized page is refused before rendering.
* Live OCR (render + Tesseract) runs only when ``PADOS_TESSERACT`` names a Tesseract binary; otherwise it is
  skipped, and live scanned-PDF OCR stays NOT_VALIDATED.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from pados.capability.adapter import CapabilityAdapterError
from pados.execution.bounded_process import BoundedRun
from pados.packs.ocr import _isolated
from pados.packs.ocr._raster_worker import png_gray
from pados.packs.ocr.engines import _TSV_HEADER, TesseractConfig
from pados.packs.ocr.raster import ocr_pdf_pages, page_fonts_missing, render_page_png
from tests.elevated import refused_because_elevated
from tests.pdf_fonts import one_page

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ocr"


def test_the_png_encoder_writes_a_valid_grayscale_header() -> None:
    image = png_gray(3, 2, bytes(range(6)))
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    width, height, depth, color = struct.unpack(">IIBB", image[16:26])
    assert (width, height, depth, color) == (3, 2, 8, 0)


def test_missing_containment_refuses_before_starting_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[object] = []
    monkeypatch.setattr(_isolated, "isolation_refusal", lambda: "PRIVILEGED_ELEVATED")
    monkeypatch.setattr("pados.packs.ocr.raster.run_bounded", lambda *a, **k: started.append(a))
    with pytest.raises(CapabilityAdapterError) as excinfo:
        render_page_png(b"%PDF-1.4", 1)
    assert excinfo.value.code == "OCR_ISOLATION_UNAVAILABLE" and started == []


def test_a_page_renders_to_a_png_of_the_expected_size() -> None:
    pdf = (FIXTURES / "text_and_scan.pdf").read_bytes()
    width, height, image = render_page_png(pdf, 2, dpi=72)
    assert (width, height) == (612, 792) and image.startswith(b"\x89PNG")


def _refused(pdf: bytes) -> bool:
    """As administrator nothing is drawn, and there is no reason to tell."""
    return refused_because_elevated(lambda: render_page_png(pdf, 1), "OCR_ISOLATION_UNAVAILABLE") and not page_fonts_missing(pdf, 1)


_NOWHERE = b"<</Type/Font/Subtype/TrueType/BaseFont/NoSuchFontAnywhere/Encoding/WinAnsiEncoding>>"


def test_a_page_says_that_its_font_is_nowhere() -> None:
    page = one_page(_NOWHERE, b"(Wage 41)")
    assert _refused(page) or page_fonts_missing(page, 1) is True


@pytest.mark.parametrize("text", [b"(   )", b"3 Tr (Wage 41)"])
def test_text_that_nobody_sees_is_no_reason(text: bytes) -> None:
    page = one_page(_NOWHERE, text)
    assert _refused(page) or page_fonts_missing(page, 1) is False


def test_a_page_with_very_much_text_is_drawn_and_looked_at_within_the_limits() -> None:
    """To look up each text among all signs of the page took more than the 30 seconds that the page has; now it is about one."""
    page = one_page(_NOWHERE, b"( ) Tj " * 5000 + b"(Wage 41) Tj 3 Tr " + (b"(" + b"x" * 10_000 + b") Tj ") * 100 + b"( )")
    if _refused(page):
        return
    assert render_page_png(page, 1, dpi=72)[:2] == (300, 140)
    assert page_fonts_missing(page, 1) is True  # so the look came to its end


def test_a_look_at_the_fonts_that_fails_only_leaves_the_reason_out(monkeypatch: pytest.MonkeyPatch) -> None:
    assert page_fonts_missing(b"not a pdf", 1) is False
    monkeypatch.setattr("pados.packs.ocr.raster.run_bounded", lambda *_args, **_more: BoundedRun(4, b"", 0))
    assert page_fonts_missing(one_page(_NOWHERE, b"(Wage 41)"), 1) is False


@pytest.mark.parametrize(("sign", "asked"), [("", [1, 2]), ("text", [])])
def test_the_fonts_are_looked_at_only_when_a_page_gave_no_text(monkeypatch: pytest.MonkeyPatch, sign: str, asked: list[int]) -> None:
    row = "\t".join(_TSV_HEADER) + "\n1\t1\t0\t0\t0\t0\t0\t0\t9\t9\t-1\t\n" + (
        f"5\t1\t1\t1\t1\t1\t1\t1\t5\t5\t90\t{sign}\n" if sign else "")
    looked: list[int] = []
    monkeypatch.setattr("pados.packs.ocr.raster.render_page_png", lambda *_args, **_more: (1, 1, b""))
    monkeypatch.setattr("pados.packs.ocr.raster.run_tesseract", lambda *_: BoundedRun(0, row.encode(), 0))
    monkeypatch.setattr("pados.packs.ocr.raster.page_fonts_missing", lambda _pdf, page: looked.append(page) or page == 2)
    told: list[int] = []
    ocr_pdf_pages(b"", [1, 2], TesseractConfig(Path(os.path.abspath("tesseract")), "5"), fonts_missing=told.append)
    assert (looked, told) == (asked, asked[1:])


def test_a_page_without_text_or_with_a_known_font_names_no_reason() -> None:
    page = one_page(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>", b"(Wage 41)")
    assert _refused(page) or page_fonts_missing(page, 1) is False
    assert page_fonts_missing((FIXTURES / "text_and_scan.pdf").read_bytes(), 2) is False


@pytest.mark.parametrize(("pdf", "page", "kwargs", "code"), [
    ("fixture", 9, {}, "RASTER_PAGE_OUT_OF_RANGE"),
    (b"not a pdf", 1, {}, "RASTER_PDF_UNREADABLE"),
    ("fixture", 1, {"dpi": 600, "max_pixels": 1000}, "RASTER_TOO_LARGE"),
])
def test_refusals_are_closed_codes(pdf: object, page: int, kwargs: dict[str, int], code: str) -> None:
    payload = (FIXTURES / "text_and_scan.pdf").read_bytes() if pdf == "fixture" else pdf
    with pytest.raises(CapabilityAdapterError) as excinfo:
        render_page_png(payload, page, **kwargs)  # type: ignore[arg-type]
    assert excinfo.value.code == code


def test_nothing_is_rendered_after_the_caller_ends_the_work(monkeypatch: pytest.MonkeyPatch) -> None:
    rendered: list[int] = []
    blank = "\t".join(_TSV_HEADER) + "\n1\t1\t0\t0\t0\t0\t0\t0\t9\t9\t-1\t\n"

    def render(_pdf: bytes, page: int, **_: object) -> tuple[int, int, bytes]:
        rendered.append(page)
        return 1, 1, b""

    monkeypatch.setattr("pados.packs.ocr.raster.render_page_png", render)
    monkeypatch.setattr("pados.packs.ocr.raster.run_tesseract", lambda *_: BoundedRun(0, blank.encode(), 0))

    def before(page: int) -> None:
        if page == 3:
            raise TimeoutError

    with pytest.raises(TimeoutError):
        ocr_pdf_pages(b"", [1, 2, 3, 4], TesseractConfig(Path(os.path.abspath("tesseract")), "5"), before_page=before)
    assert rendered == [1, 2]


@pytest.mark.skipif(not os.environ.get("PADOS_TESSERACT"),
                    reason="live OCR needs a Tesseract binary (PADOS_TESSERACT)")
def test_live_scanned_pdf_ocr() -> None:  # pragma: no cover - environment dependent
    config = TesseractConfig(executable=Path(os.environ["PADOS_TESSERACT"]), engine_version="5",
                             tessdata_dir=Path(data) if (data := os.environ.get("PADOS_TESSDATA")) else None)
    pdf = Path(os.environ.get("PADOS_SCANNED_PDF", FIXTURES / "text_and_scan.pdf")).read_bytes()
    result = ocr_pdf_pages(pdf, [1], config)
    assert result.pages and result.pages[0].lines
