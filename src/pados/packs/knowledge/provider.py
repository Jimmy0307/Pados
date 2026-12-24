# SPDX-License-Identifier: AGPL-3.0-only
"""``TOOLS``: the OCR, files, drawings and document intelligence packs as the tools of project knowledge.

Registered in ``pyproject.toml`` under ``pados.knowledge_tools``. Each pack is imported when its tool is first used, so
the contained document worker loads the Office reader and nothing else. Pack errors leave as ``ToolError`` with a
closed code.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pados.project_knowledge.tools import (
    OCR_NOT_INSTALLED,
    KnowledgeTools,
    LocalModel,
    OcrSettings,
    PageText,
    SemanticComponent,
    ToolError,
)

if TYPE_CHECKING:
    from pados.packs.document_intelligence.embedding_component import EmbeddingComponent
    from pados.packs.document_intelligence.local_models import EngineIdentity, PinnedTextEmbedder
    from pados.packs.document_intelligence.model_pin import ModelPin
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


class DrawingFiles:
    def read(self, data: bytes) -> dict[str, Any]:
        from pados.packs.drawings.errors import DrawingError
        from pados.packs.drawings.passages import read_document

        try:
            return read_document(data)
        except DrawingError as exc:
            code = exc.code
        raise ToolError(code)


QUESTION_SECONDS = 30.0  # an import goes on after this, however many questions come


class PinnedEmbedder:
    """The pinned model with the prefixes it was trained with. ``component`` answers for the engine.

    Passages are computed a few at a time, and a question that is waiting goes first: a search during a long import
    waits for one small batch, not for the import.
    """

    def __init__(self, engine: PinnedTextEmbedder, component: EmbeddingComponent) -> None:
        self._engine, self._component = engine, component
        self._turn, self._questions = threading.Condition(), 0

    def unavailable(self) -> str | None:
        return self._component.engine_unavailable() or self._engine.status()

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        recipe = self._engine.pin.recipe
        found: list[tuple[float, ...]] = []
        for start in range(0, len(texts), self._engine.pin.max_batch):
            with self._turn:
                self._turn.wait_for(lambda: not self._questions, timeout=QUESTION_SECONDS)
            part = texts[start:start + self._engine.pin.max_batch]
            found += self._vectors([(recipe.passage_prefix if recipe else "") + text for text in part])
        return found

    def embed_query(self, text: str) -> tuple[float, ...]:
        recipe = self._engine.pin.recipe
        with self._turn:
            self._questions += 1
        try:
            return self._vectors([(recipe.query_prefix if recipe else "") + text])[0]
        finally:
            with self._turn:
                self._questions -= 1
                self._turn.notify_all()

    def _vectors(self, texts: list[str]) -> list[tuple[float, ...]]:
        from pados.packs.document_intelligence.local_models import LocalModelError

        if reason := self._component.engine_unavailable():
            raise ToolError(reason)
        try:
            return list(self._engine.embed(texts).vectors)
        except LocalModelError as exc:
            code = exc.code
        raise ToolError(code)


def _identity(component: EmbeddingComponent) -> EngineIdentity:
    from pados.packs.document_intelligence.embedding_component import ENGINES
    from pados.packs.document_intelligence.local_models import PROVIDERS, EngineIdentity

    versions = {wheel.project: wheel.version for wheel in next(iter(ENGINES.values())).wheels}
    return EngineIdentity(engine="tokenizers", engine_version=versions["tokenizers"], runtime="onnxruntime",
                          runtime_version=versions["onnxruntime"], providers=PROVIDERS, device="cpu",
                          threads=component.pin.threads)


class PinnedModels:
    """Model files are verified and only read, except by the installation that a person starts. One engine per model
    folder serves the whole process, so the model is in memory once and computes one request at a time."""

    def __init__(self) -> None:
        self._components: dict[Path, EmbeddingComponent] = {}
        self._embedders: dict[Path, PinnedEmbedder] = {}
        self._lock = threading.Lock()

    def root(self) -> Path:
        from pados.packs.document_intelligence.local_models import default_model_root

        return default_model_root()

    def embedder(self, pin_id: str) -> LocalModel:
        from pados.packs.document_intelligence.local_models import PinnedTextEmbedder

        component = self._component()
        if component.pin.pin_id != pin_id:
            raise ToolError("MODEL_PIN_UNKNOWN")
        with self._lock:
            if component.root not in self._embedders:
                engine = PinnedTextEmbedder(component.pin, component.model_folder, factory=_factory(component),
                                            identity=_identity(component))
                self._embedders[component.root] = PinnedEmbedder(engine, component)
            return self._embedders[component.root]

    def component(self) -> SemanticComponent:
        return self._component()

    def _component(self) -> EmbeddingComponent:
        from pados.packs.document_intelligence.embedding_component import EmbeddingComponent

        root = self.root()
        with self._lock:
            return self._components.setdefault(root, EmbeddingComponent(root))


def _factory(component: EmbeddingComponent) -> Callable[[ModelPin, Path], Any]:
    def load(pin: ModelPin, directory: Path) -> Any:
        from pados.packs.document_intelligence.engine_bundle import EngineError
        from pados.packs.document_intelligence.local_models import LocalModelError
        from pados.packs.document_intelligence.onnx_engine import onnx_embedding

        try:
            component.activate()
        except EngineError as exc:
            raise LocalModelError(exc.code) from None
        return onnx_embedding(pin, directory)
    return load


TOOLS = KnowledgeTools(ocr=TesseractReader(), office=OfficeFiles(), drawings=DrawingFiles(), models=PinnedModels())
