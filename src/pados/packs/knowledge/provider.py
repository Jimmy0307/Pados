# SPDX-License-Identifier: AGPL-3.0-only
"""``TOOLS``: the OCR, files and document intelligence packs as the tools of project knowledge.

Registered in ``pyproject.toml`` under ``pados.knowledge_tools``. Each pack is imported when its tool is first used, so
the contained document worker loads the Office reader and nothing else. Pack errors leave as ``ToolError`` with a
closed code.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pados.project_knowledge.tools import (
    OCR_NOT_INSTALLED,
    KnowledgeTools,
    LocalModel,
    OcrSettings,
    PageText,
    ToolError,
)

if TYPE_CHECKING:
    from pados.packs.document_intelligence.local_models import PinnedTextEmbedder
    from pados.packs.ocr.engines import TesseractConfig
    from pados.packs.ocr.normalize import EngineResult


def _tesseract(settings: OcrSettings) -> TesseractConfig | None:
    from pados.execution.rlimit_exec import executable_refusal
    from pados.packs.ocr.engines import TesseractConfig

    if not settings.executable:
        return None
    try:
        config = TesseractConfig(Path(settings.executable), settings.engine_version,
                                 Path(settings.tessdata_dir) if settings.tessdata_dir else None)
    except ValueError:
        return None
    return config if executable_refusal(str(config.executable)) is None else None


def _configured(settings: OcrSettings) -> TesseractConfig:
    config = _tesseract(settings)
    if config is None:
        raise ToolError(OCR_NOT_INSTALLED)
    return config


def _pages(result: EngineResult) -> tuple[PageText, ...]:
    return tuple(PageText(page.page_number, "\n".join(line.text for line in page.lines)) for page in result.pages)


class TesseractReader:
    def usable(self, settings: OcrSettings) -> bool:
        return _tesseract(settings) is not None

    def image(self, data: bytes, settings: OcrSettings) -> tuple[PageText, ...]:
        from pados.capability.adapter import CapabilityAdapterError
        from pados.execution.bounded_process import BoundedRunError, run_bounded
        from pados.packs.ocr.contracts import OcrContractError
        from pados.packs.ocr.engines import parse_tesseract_tsv, tesseract_argv, tesseract_environment

        config = _configured(settings)
        try:
            run = run_bounded(tesseract_argv(config, settings.languages), stdin=data, env=tesseract_environment(),
                              budget=config.budget)
            if run.returncode != 0:
                raise ToolError("OCR_FAILED")
            return _pages(parse_tesseract_tsv(run.stdout.decode("utf-8", errors="replace")))
        except (BoundedRunError, CapabilityAdapterError, OcrContractError):
            raise ToolError("OCR_FAILED") from None

    def pdf_pages(self, data: bytes, pages: Sequence[int], settings: OcrSettings) -> tuple[PageText, ...]:
        from pados.capability.adapter import CapabilityAdapterError
        from pados.packs.ocr.contracts import OcrContractError
        from pados.packs.ocr.raster import ocr_pdf_pages

        config = _configured(settings)
        try:
            return _pages(ocr_pdf_pages(data, pages, config, languages=settings.languages))
        except CapabilityAdapterError as exc:
            missing = exc.code == "RASTER_ENGINE_NOT_INSTALLED"
            raise ToolError("OCR_RASTER_ENGINE_NOT_INSTALLED" if missing else "OCR_FAILED") from None
        except OcrContractError:
            raise ToolError("OCR_FAILED") from None


class OfficeFiles:
    def read(self, data: bytes, media_type: str) -> dict[str, Any]:
        from pados.packs.files.errors import ReadError
        from pados.packs.files.office import read_office

        try:
            return read_office(data, media_type)
        except ReadError as exc:
            code = exc.code
        raise ToolError(code)


class PinnedEmbedder:
    def __init__(self, engine: PinnedTextEmbedder) -> None:
        self._engine = engine

    def unavailable(self) -> str | None:
        return self._engine.status()

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        from pados.packs.document_intelligence.local_models import LocalModelError

        try:
            return list(self._engine.embed(texts).vectors)
        except LocalModelError as exc:
            code = exc.code
        raise ToolError(code)


class PinnedModels:
    """Model files are verified, only ever read, and never downloaded by PADOS."""

    def root(self) -> Path:
        from pados.packs.document_intelligence.local_models import default_model_root

        return default_model_root()

    def embedder(self, pin_id: str) -> LocalModel:
        from pados.packs.document_intelligence.local_models import PinnedTextEmbedder
        from pados.packs.document_intelligence.model_pin import load_pin

        return PinnedEmbedder(PinnedTextEmbedder(load_pin(pin_id), self.root() / pin_id))


TOOLS = KnowledgeTools(ocr=TesseractReader(), office=OfficeFiles(), models=PinnedModels())
