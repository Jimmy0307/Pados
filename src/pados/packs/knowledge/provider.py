# SPDX-License-Identifier: AGPL-3.0-only
"""``TOOLS``: the OCR, files, drawings and document intelligence packs as the tools of project knowledge.

Registered in ``pyproject.toml`` under ``pados.knowledge_tools``. Each pack is imported when its tool is first used, so
the contained document worker loads the Office reader and nothing else. Pack errors leave as ``ToolError`` with a
closed code.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pados.project_knowledge.tools import (
    OCR_NOT_INSTALLED,
    TEXT_REFUSED,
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
    from pados.packs.document_intelligence.model_worker import WorkerEngine
    from pados.packs.knowledge.worker_care import Budget, CareLimits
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


def _pages(result: EngineResult, fonts_missing: Collection[int] = ()) -> tuple[PageText, ...]:
    return tuple(PageText(page.page_number, "\n".join(line.text for line in page.lines), page.page_number in fonts_missing)
                 for page in result.pages)


NOT_CONFINED = "KNOWLEDGE_ISOLATION_UNAVAILABLE"
_PAGE_CODES = {"RASTER_ENGINE_NOT_INSTALLED": "OCR_RASTER_ENGINE_NOT_INSTALLED", "OCR_ISOLATION_UNAVAILABLE": NOT_CONFINED,
               "OCR_LANGUAGE_NOT_INSTALLED": "OCR_LANGUAGE_NOT_INSTALLED", "OCR_DISK_FULL": "KNOWLEDGE_DISK_FULL"}


class TesseractReader:
    def usable(self, settings: OcrSettings) -> bool:
        return _tesseract(settings) is not None

    def image(self, data: bytes, settings: OcrSettings) -> tuple[PageText, ...]:
        from pados.capability.adapter import CapabilityAdapterError
        from pados.execution.bounded_process import BoundedRunError, RunFailure
        from pados.packs.ocr.contracts import OcrContractError
        from pados.packs.ocr.engines import parse_tesseract_tsv, run_tesseract

        config = _configured(settings)
        try:
            run = run_tesseract(config, settings.languages, data)
            if run.returncode != 0:
                raise ToolError("OCR_FAILED")
            return _pages(parse_tesseract_tsv(run.stdout.decode("utf-8", errors="replace")))
        except BoundedRunError as exc:
            raise ToolError({RunFailure.ISOLATION_UNAVAILABLE: NOT_CONFINED, RunFailure.DISK_FULL: "KNOWLEDGE_DISK_FULL"}.get(
                exc.reason, "OCR_FAILED")) from None
        except CapabilityAdapterError as exc:
            raise ToolError(_PAGE_CODES.get(exc.code, "OCR_FAILED")) from None
        except OcrContractError:
            raise ToolError("OCR_FAILED") from None

    def pdf_pages(self, data: bytes, pages: Sequence[int], settings: OcrSettings,
                  before_page: Callable[[int], None]) -> tuple[PageText, ...]:
        from pados.capability.adapter import CapabilityAdapterError
        from pados.packs.ocr.contracts import OcrContractError
        from pados.packs.ocr.raster import ocr_pdf_pages

        config, fonts_missing = _configured(settings), set[int]()
        try:
            return _pages(ocr_pdf_pages(data, pages, config, languages=settings.languages, before_page=before_page,
                                        fonts_missing=fonts_missing.add), fonts_missing)
        except CapabilityAdapterError as exc:
            raise ToolError(_PAGE_CODES.get(exc.code, "OCR_FAILED")) from None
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


TEXT_MAY_END_IT = frozenset({"LOCAL_MODEL_TIMEOUT", "MODEL_WORKER_EXITED", "MODEL_WORKER_MEMORY_LIMIT", "MODEL_WORKER_MEMORY_REFUSED",
                             "MODEL_WORKER_PROTOCOL_INVALID", "MODEL_WORKER_OUTPUT_TOO_LARGE"})
MAY_BE_THE_COMPUTER = frozenset({"LOCAL_MODEL_TIMEOUT", "MODEL_WORKER_MEMORY_LIMIT", "MODEL_WORKER_MEMORY_REFUSED"})
_CONTROL = "a"
BUSY = "LOCAL_MODEL_BUSY"  # more texts wait than ``CareLimits`` allows
QUESTION_SECONDS = 30.0  # an import goes on after this, however many questions come
ANSWER_SECONDS = 60.0  # for one batch of the worker; a batch takes about a second


class PinnedEmbedder:
    """The pinned model with the prefixes it was trained with. ``component`` answers for the engine.

    Passages are computed a few at a time, and a question that is waiting goes first: a search during a long import
    waits for one small batch, not for the import. More than a few at a time are refused, so a slow or hanging worker
    cannot collect the server's threads.
    """

    def __init__(self, engine: PinnedTextEmbedder, component: EmbeddingComponent, limits: CareLimits | None = None) -> None:
        from pados.packs.knowledge.refused_texts import RefusedTexts  # not for the document worker
        from pados.packs.knowledge.worker_care import CareLimits, WorkerCare

        self._engine, self._component, self._limits = engine, component, limits or CareLimits()
        self._turn, self._questions, self._imports = threading.Condition(), 0, 0
        self._care = WorkerCare(lambda: self._engine.unload(), self._limits)
        self._refused = RefusedTexts(component.root, engine.pin.pin_id)
        self._failed_batch: frozenset[str] = frozenset()  # the last one that ended the worker

    def unavailable(self) -> str | None:
        return self._component.engine_unavailable() or self._engine.status() or (
            self._care.questions.refusal() and self._care.passages.refusal())  # one of the two can still use the model

    @contextmanager
    def _importing(self) -> Iterator[None]:
        with self._turn:
            if self._imports >= self._limits.waiting:
                raise ToolError(BUSY)
            self._imports += 1
        try:
            yield
        finally:
            with self._turn:
                self._imports -= 1

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        recipe = self._engine.pin.recipe
        wanted = [(recipe.passage_prefix if recipe else "") + text for text in texts]
        found: list[tuple[float, ...]] = []
        with self._importing():
            if self._refused.any_of(wanted):  # before the others are computed for nothing
                raise ToolError(TEXT_REFUSED)
            for start in range(0, len(wanted), self._engine.pin.max_batch):
                with self._turn:
                    self._turn.wait_for(lambda: not self._questions, timeout=QUESTION_SECONDS)
                found += self._vectors(wanted[start:start + self._engine.pin.max_batch], self._care.passages)
        return found

    def embed_query(self, text: str) -> tuple[float, ...]:
        recipe = self._engine.pin.recipe
        with self._turn:
            if self._questions >= self._limits.waiting:
                raise ToolError(BUSY)
            self._questions += 1
        try:
            return self._vectors([(recipe.query_prefix if recipe else "") + text], self._care.questions)[0]
        finally:
            with self._turn:
                self._questions -= 1
                self._turn.notify_all()

    def _vectors(self, texts: list[str], budget: Budget) -> list[tuple[float, ...]]:
        if self._refused.any_of(texts):
            raise ToolError(TEXT_REFUSED)
        again = len(texts) == 1 and budget is self._care.passages  # a person does not wait for a second try
        while True:
            try:
                return self._computed(texts, budget)
            except ToolError as exc:
                if len(texts) > 1 and exc.code in TEXT_MAY_END_IT:
                    self._failed_batch = frozenset(texts)
                if len(texts) > 1 or exc.code not in TEXT_MAY_END_IT:
                    raise
                if self._to_blame(texts[0], budget, exc.code):
                    raise ToolError(TEXT_REFUSED) from None
                if not again:
                    raise
                again = False

    def _to_blame(self, text: str, budget: Budget, code: str) -> bool:
        """Whether it is this text that ends the worker: it did so twice, and another text can be read."""
        for_now = code in MAY_BE_THE_COMPUTER
        if not self._refused.suspected(text, for_now=for_now):
            return False
        try:
            self._computed([_CONTROL], budget)
        except ToolError:
            return False
        if for_now:
            self._refused.add_for_now(text)
        else:
            self._refused.add(text)
        in_batch, self._failed_batch = text in self._failed_batch, frozenset()
        budget.forgive(3 if in_batch else 2)  # its batch failed first
        return True

    def _computed(self, texts: list[str], budget: Budget) -> list[tuple[float, ...]]:
        from pados.packs.document_intelligence.local_models import LocalModelError

        if reason := self._component.engine_unavailable() or budget.refusal():
            raise ToolError(reason)
        with self._care.use():
            try:
                return list(self._engine.embed(texts).vectors)
            except LocalModelError as exc:
                code = exc.code
            if budget.failed(code):
                self._engine.unload()  # the next text starts a worker under the longer deadline of a start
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


def worker_engine(component: EmbeddingComponent) -> WorkerEngine:
    from pados.packs.document_intelligence.engine_bundle import EngineError
    from pados.packs.document_intelligence.local_models import LocalModelError
    from pados.packs.document_intelligence.model_worker import WorkerEngine

    try:
        return WorkerEngine("onnx", component.bundle())
    except EngineError as exc:
        raise LocalModelError(exc.code) from None


def _factory(component: EmbeddingComponent) -> Callable[[ModelPin, Path], Any]:
    """The model runs in a worker of its own, never in this process: a crash, a hang or its memory stay there."""
    def load(pin: ModelPin, directory: Path) -> Any:
        from pados.packs.document_intelligence.model_worker import subprocess_factory

        return subprocess_factory(worker_engine(component), deadline=ANSWER_SECONDS)(pin, directory)
    return load


TOOLS = KnowledgeTools(ocr=TesseractReader(), office=OfficeFiles(), drawings=DrawingFiles(), models=PinnedModels())
