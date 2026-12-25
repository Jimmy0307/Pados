# SPDX-License-Identifier: AGPL-3.0-only
"""The contained worker for real, file names, format checks and the honest OCR state."""
from __future__ import annotations

import dataclasses
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

from pados.config import Settings
from pados.project_knowledge import extraction, tools
from pados.project_knowledge.errors import AUTOMATIC_RETRY, KnowledgeError
from pados.project_knowledge.extraction import OcrSettings, extract
from pados.project_knowledge.formats import FORMATS, check_content, format_of, safe_file_name
from pados.project_knowledge.page_notes import page_note
from pados.project_knowledge.parsers import PARSERS
from pados.project_knowledge.service import KnowledgeService
from pados.project_knowledge.tools import PageText
from pados.work_kinds.writing import warning_notes
from tests.elevated import refused_because_elevated
from tests.project_knowledge.files import docx, paragraph
from tests.unit.test_p2_11_pdf_isolation import text_pdf

NO_OCR = OcrSettings()


def _code(name: str, data: bytes, ocr: OcrSettings = NO_OCR) -> str:
    with pytest.raises(KnowledgeError) as refused:
        extract(format_of(name), data, ocr)
    return refused.value.code


def test_every_format_has_a_parser_or_goes_to_pdf_or_ocr() -> None:
    assert {item.kind for item in FORMATS if not item.needs_ocr} == {"pdf", *PARSERS}


def test_the_contained_worker_reads_a_document_and_reports_a_closed_code() -> None:
    result = extract(format_of("a.docx"), docx(paragraph("標題", "Heading1") + paragraph("內容 text")), NO_OCR)
    assert (result.title, result.units[0].text) == ("標題", "標題\n內容 text")
    assert _code("a.json", b"{") == "KNOWLEDGE_FILE_MALFORMED"


def test_a_pdf_keeps_its_pages() -> None:
    result = extract(format_of("a.PDF"), text_pdf(["first page", "second page"]), NO_OCR)
    assert [unit.anchor for unit in result.units] == [{"kind": "page", "page": 1}, {"kind": "page", "page": 2}]


def test_a_worker_past_its_time_is_stopped_and_can_be_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extraction, "BUDGET", dataclasses.replace(extraction.BUDGET, wall_seconds=1.0))
    hangs = [sys.executable, "-I", "-c", "import time; time.sleep(60)"]
    real = extraction.run_bounded
    monkeypatch.setattr(extraction, "run_bounded", lambda _command, **options: real(hangs, **options))
    code = _code("a.txt", b"hello")
    assert code == "KNOWLEDGE_PARSE_TIMEOUT" and KnowledgeError(code).retryable


def test_images_and_scans_say_that_no_ocr_engine_is_installed(tmp_path: Path) -> None:
    assert _code("scan.png", b"\x89PNG\r\n\x1a\n") == "OCR_ENGINE_NOT_INSTALLED"
    assert _code("scan.pdf", text_pdf([""])) == "OCR_ENGINE_NOT_INSTALLED"
    for path in (str(tmp_path / "missing.exe"), "relative/tesseract"):
        assert OcrSettings(executable=path).state == "OCR_ENGINE_NOT_INSTALLED"


def test_a_program_that_is_not_tesseract_never_produces_text() -> None:
    # In a Linux venv the interpreter is a symlink, which the adapter refuses before it starts anything.
    assert _code("scan.png", b"\x89PNG\r\n\x1a\n", OcrSettings(executable=sys.executable)) in {
        "OCR_FAILED", "OCR_ENGINE_NOT_INSTALLED"}


@pytest.mark.parametrize("name", ["", "..", "a/b.txt", "a\\b.txt", "C:x.txt", "a\nb.txt", "a\u202etxt.exe", "x" * 201])
def test_a_file_name_that_could_mislead_or_escape_is_refused(name: str) -> None:
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_FILE_NAME_INVALID"):
        safe_file_name(name)


def test_ordinary_names_pass_and_the_content_must_agree() -> None:
    assert safe_file_name(" 研究 計畫 (v2).docx ") == "研究 計畫 (v2).docx"
    for name, head in (("a.txt", b"PK\x03\x04"), ("a.docx", b"plain"), ("a.pdf", b"PK\x03\x04"), ("a.png", b"GIF8")):
        with pytest.raises(KnowledgeError, match="KNOWLEDGE_CONTENT_MISMATCH"):
            check_content(format_of(name), head)
    for name in ("a.exe", "a", ".txt", "a.docm"):
        with pytest.raises(KnowledgeError, match="KNOWLEDGE_FORMAT_UNSUPPORTED"):
            format_of(name)


class _Pages:
    """An engine that reads nothing and only turns the pages."""

    def __init__(self) -> None:
        self.read: list[int] = []

    def usable(self, _settings: OcrSettings) -> bool:
        return True

    def pdf_pages(self, _data: bytes, pages: Sequence[int], _settings: OcrSettings, before_page: Callable[[int], None]) -> tuple[PageText, ...]:
        for page in pages:
            before_page(page)
            self.read.append(page)
        return tuple(PageText(page, "text") for page in pages)


@pytest.fixture
def scan(monkeypatch: pytest.MonkeyPatch) -> tuple[_Pages, bytes]:
    reader = _Pages()
    for module in (extraction, tools):
        monkeypatch.setattr(module, "load_tools", lambda: SimpleNamespace(ocr=reader))
    return reader, text_pdf([""] * 3)


def test_a_scan_is_looked_at_before_each_page(scan: tuple[_Pages, bytes]) -> None:
    reader, pdf = scan
    looked: list[tuple[int, int]] = []
    assert len(extract(format_of("a.pdf"), pdf, NO_OCR, lambda done, total: looked.append((done, total))).units) == 3
    assert looked == [(0, 3), (1, 3), (2, 3)] and reader.read == [1, 2, 3]


def test_a_scan_ends_before_the_next_page_when_it_is_cancelled(scan: tuple[_Pages, bytes]) -> None:
    def look(done: int, _total: int) -> None:
        if done == 1:
            raise KnowledgeError("KNOWLEDGE_INTERRUPTED")

    with pytest.raises(KnowledgeError, match="^KNOWLEDGE_INTERRUPTED"):
        extract(format_of("a.pdf"), scan[1], NO_OCR, look)
    assert scan[0].read == [1]


def _refused(data: bytes) -> bool:
    return refused_because_elevated(lambda: extract(format_of("a.pdf"), data, NO_OCR))


def _reads(monkeypatch: pytest.MonkeyPatch, reader: _Pages, *pages: PageText) -> None:
    monkeypatch.setattr(reader, "pdf_pages", lambda *_args: pages)


def test_a_scan_names_its_pages_without_text(scan: tuple[_Pages, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    if _refused(scan[1]):
        return
    _reads(monkeypatch, scan[0], PageText(1, "text"), PageText(2, " \n", fonts_missing=True), PageText(3, ""))
    read = extract(format_of("a.pdf"), scan[1], NO_OCR)
    assert read.warnings == ("TEXT_FROM_OCR", "NO_TEXT_ON_PAGES:2:2-3", "PAGE_FONTS_MISSING:1:2")
    assert [unit.anchor["page"] for unit in read.units] == [1]


def test_a_page_with_text_is_not_said_to_lack_its_font(scan: tuple[_Pages, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    if _refused(scan[1]):
        return
    _reads(monkeypatch, scan[0], *(PageText(page, "text", fonts_missing=True) for page in (1, 2, 3)))
    assert extract(format_of("a.pdf"), scan[1], NO_OCR).warnings == ("TEXT_FROM_OCR",)


@pytest.mark.parametrize(("fonts_missing", "code"), [(False, "KNOWLEDGE_PAGES_EMPTY"), (True, "KNOWLEDGE_PAGE_FONTS_MISSING")])
def test_a_scan_without_any_text_is_no_success(scan: tuple[_Pages, bytes], monkeypatch: pytest.MonkeyPatch, fonts_missing: bool, code: str) -> None:
    if _refused(scan[1]):
        return
    _reads(monkeypatch, scan[0], PageText(1, ""), PageText(2, " ", fonts_missing=fonts_missing), PageText(3, ""))
    with pytest.raises(KnowledgeError, match=f"^{code}"):
        extract(format_of("a.pdf"), scan[1], NO_OCR)


def test_a_pdf_with_a_text_layer_names_its_pages_without_text() -> None:
    if _refused(text_pdf(["one", ""])):
        return
    read = extract(format_of("a.pdf"), text_pdf(["one", "", "three", "", ""]), NO_OCR)
    assert read.warnings == ("NO_TEXT_ON_PAGES:3:2,4-5",)
    assert extract(format_of("a.pdf"), text_pdf(["one", "two"]), NO_OCR).warnings == ()


def test_a_long_list_of_pages_is_cut_and_says_so() -> None:
    note, = page_note("NO_TEXT_ON_PAGES", range(1, 401, 2))
    assert note.startswith("NO_TEXT_ON_PAGES:200:1,3,5,") and note.endswith(",99,…") and page_note("X", ()) == ()


def test_the_notes_about_pages_read_as_facts_in_both_languages() -> None:
    notes = ("NO_TEXT_ON_PAGES:3:3,7-8", "PAGE_FONTS_MISSING:1:7", "PAGES_WITHOUT_TEXT:2")
    english, chinese = warning_notes(notes, "en"), warning_notes(notes, "zh")
    assert english[0] == "no text was found on 3 pages: 3, 7-8" and english[1].startswith("likely reason on page 7: ")
    assert chinese[0] == "有 3 頁找不到文字：第 3, 7-8 頁" and chinese[1].startswith("第 7 頁的可能原因")
    assert english[2] == "2 pages without readable text"  # stored by an earlier PADOS


def test_all_pages_of_a_scan_together_have_a_limit_of_time(scan: tuple[_Pages, bytes], monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 10.0, 50.0, 70.0])  # the start, then before each page
    monkeypatch.setattr(extraction, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(KnowledgeError, match="^KNOWLEDGE_OCR_TOO_LONG") as told:
        extract(format_of("a.pdf"), scan[1], OcrSettings(max_seconds=60.0))
    assert scan[0].read == [1, 2] and told.value.retryable and told.value.code not in AUTOMATIC_RETRY


def test_the_limit_of_time_is_half_an_hour_and_can_be_set(tmp_path: Path) -> None:
    def seconds(**values: str) -> float:
        return KnowledgeService(Settings(_env_file=None, **values), staging_folder=tmp_path).ocr.max_seconds

    assert (seconds(), seconds(PADOS_KNOWLEDGE_OCR_MAX_SECONDS="7200")) == (1800, 7200)
    with pytest.raises(ValueError):
        seconds(PADOS_KNOWLEDGE_OCR_MAX_SECONDS="0")
