# SPDX-License-Identifier: AGPL-3.0-only
"""The contained worker for real, file names, format checks and the honest OCR state."""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import pytest

from pados.project_knowledge import extraction
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import OcrSettings, extract
from pados.project_knowledge.formats import FORMATS, check_content, format_of, safe_file_name
from pados.project_knowledge.parsers import PARSERS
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
    monkeypatch.setattr(extraction, "run_bounded", lambda _command, **options: real(hangs, **{**options, "self_limiting": False}))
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
