# SPDX-License-Identifier: AGPL-3.0-only
"""Real OCR through the product path. Runs when ``PADOS_TESSERACT`` and ``PADOS_TESSDATA`` name an installed engine."""
from __future__ import annotations

import dataclasses
import io
import os
import shutil
from pathlib import Path

import pytest

from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import OcrSettings, extract
from pados.project_knowledge.formats import format_of
from pados.project_knowledge.tools import load_tools
from tests.elevated import refused_because_elevated
from tests.pdf_fonts import one_page

pytestmark = pytest.mark.skipif(not (os.environ.get("PADOS_TESSERACT") and os.environ.get("PADOS_TESSDATA")),
                                reason="live OCR needs a Tesseract engine (PADOS_TESSERACT, PADOS_TESSDATA)")


def _settings(*languages: str) -> OcrSettings:
    return OcrSettings(executable=os.environ["PADOS_TESSERACT"], engine_version="5",
                       tessdata_dir=os.environ["PADOS_TESSDATA"], languages=languages)


def _picture(text: str, font: str | None = None) -> bytes:
    image_module, draw, fonts = (pytest.importorskip(f"PIL.{name}") for name in ("Image", "ImageDraw", "ImageFont"))
    image = image_module.new("RGB", (1500, 120 + 80 * len(text.splitlines())), "white")
    face = fonts.truetype(font, 44) if font else fonts.load_default(64)
    draw.Draw(image).multiline_text((60, 60), text, fill="black", font=face, spacing=24)
    out = io.BytesIO()
    image.save(out, format="PNG", dpi=(300, 300))
    return out.getvalue()


def test_a_photo_is_read() -> None:
    """Tesseract's library writes a JPEG to a temporary file first; on Windows only its container has a place for it."""
    out = io.BytesIO()
    pytest.importorskip("PIL.Image").open(io.BytesIO(_picture("Reservoir pressure 4182 kPa"))).save(out, format="JPEG")
    assert "4182" in extract(format_of("photo.jpg"), out.getvalue(), _settings("eng")).units[0].text


def test_the_engine_may_lie_in_a_folder_of_any_name(tmp_path: Path) -> None:
    """As with ``PADOS_HOME`` in the profile of a user with a Chinese name."""
    engine = Path(os.environ["PADOS_TESSERACT"])
    if os.name != "nt":
        pytest.skip("copies the engine as it lies on Windows")
    place = tmp_path / "\u738b\u5c0f\u660e with a blank"
    (place / "data").mkdir(parents=True)
    for item in engine.parent.iterdir():
        if item == engine or item.suffix.lower() == ".dll":
            shutil.copyfile(item, place / item.name)
    shutil.copyfile(Path(os.environ["PADOS_TESSDATA"]) / "eng.traineddata", place / "data" / "eng.traineddata")
    shutil.copytree(Path(os.environ["PADOS_TESSDATA"]) / "configs", place / "data" / "configs")
    settings = OcrSettings(executable=str(place / engine.name), engine_version="5", tessdata_dir=str(place / "data"), languages=("eng",))
    assert "4182" in extract(format_of("scan.png"), _picture("Reservoir pressure 4182 kPa"), settings).units[0].text


def _scan(picture: bytes) -> bytes:
    out = io.BytesIO()
    pytest.importorskip("PIL.Image").open(io.BytesIO(picture)).save(out, format="PDF", resolution=200)
    return out.getvalue()


def test_an_image_and_a_scanned_pdf_become_text_marked_as_ocr() -> None:
    picture = _picture("Reservoir pressure 4182 kPa")
    for name, data in (("scan.png", picture), ("scan.pdf", _scan(picture))):
        found = extract(format_of(name), data, _settings("eng"))
        assert "4182" in found.units[0].text and "pressure" in found.units[0].text
        assert found.units[0].anchor["source"] == "ocr" and "TEXT_FROM_OCR" in found.warnings


def test_pages_without_text_are_named_and_a_scan_of_empty_pages_is_no_success() -> None:
    images, picture = pytest.importorskip("PIL.Image"), io.BytesIO(_picture("Reservoir pressure 4182 kPa"))
    page = images.open(picture).convert("L")
    empty, out = images.new("L", page.size, "white"), io.BytesIO()
    page.save(out, format="PDF", resolution=200, save_all=True, append_images=[empty, page, empty])
    if refused_because_elevated(lambda: extract(format_of("scan.pdf"), out.getvalue(), _settings("eng"))):
        return
    read = extract(format_of("scan.pdf"), out.getvalue(), _settings("eng"))
    assert read.warnings == ("TEXT_FROM_OCR", "NO_TEXT_ON_PAGES:2:2,4") and [unit.anchor["page"] for unit in read.units] == [1, 3]
    out = io.BytesIO()
    empty.save(out, format="PDF", resolution=200)
    with pytest.raises(KnowledgeError, match="^KNOWLEDGE_PAGES_EMPTY"):
        extract(format_of("empty.pdf"), out.getvalue(), _settings("eng"))


def test_the_reader_says_that_an_empty_page_lacks_its_font() -> None:
    """PDFium draws nothing for these signs, because no font has them."""
    font = b"<</Type/Font/Subtype/Type1/BaseFont/NoSuchFontAnywhere/Encoding<</Differences[65/g1/g2/g3]>>>>"
    ocr = load_tools().ocr
    assert ocr is not None
    if refused_because_elevated(lambda: ocr.pdf_pages(one_page(font, b"(ABC)"), (1,), _settings("eng"), lambda _page: None), "KNOWLEDGE_ISOLATION_UNAVAILABLE"):
        return
    page, = ocr.pdf_pages(one_page(font, b"(ABC)"), (1,), _settings("eng"), lambda _page: None)
    assert (page.text.strip(), page.fonts_missing) == ("", True)


def test_a_language_without_data_is_refused_and_not_read_as_another(tmp_path: Path) -> None:
    """Tesseract itself goes on with the languages that it has."""
    shutil.copytree(Path(os.environ["PADOS_TESSDATA"]) / "configs", tmp_path / "configs")
    shutil.copyfile(Path(os.environ["PADOS_TESSDATA"]) / "eng.traineddata", tmp_path / "eng.traineddata")
    picture = _picture("Reservoir pressure 4182 kPa")
    settings = dataclasses.replace(_settings("chi_tra", "eng"), tessdata_dir=str(tmp_path))
    for name, data in (("scan.png", picture), ("scan.pdf", _scan(picture))):
        with pytest.raises(KnowledgeError, match="^OCR_LANGUAGE_NOT_INSTALLED"):
            extract(format_of(name), data, settings)


def test_traditional_chinese_is_read() -> None:
    font = os.environ.get("PADOS_TEST_CJK_FONT", "")
    if not Path(font).is_file():
        pytest.skip("needs a font with Chinese characters (PADOS_TEST_CJK_FONT)")
    lines = ("本文件說明專案的知識管理方式。", "每一份文件都有版本與來源紀錄。", "搜尋結果會顯示引用的段落。")
    picture = _picture("\n".join(lines), font)
    for name, data in (("scan.png", picture), ("scan.pdf", _scan(picture))):
        text = extract(format_of(name), data, _settings("chi_tra")).units[0].text.replace(" ", "")
        assert all(word in text for word in ("知識管理", "來源紀錄", "搜尋結果")), (name, text)


def test_an_engine_that_finds_its_own_data_is_read_as_well() -> None:
    """A package of a Linux distribution: no folder of language data is configured."""
    if os.name == "nt":
        pytest.skip("on Windows the data lies beside the engine")
    settings = dataclasses.replace(_settings("eng"), tessdata_dir="")
    assert "4182" in extract(format_of("scan.png"), _picture("Reservoir pressure 4182 kPa"), settings).units[0].text
