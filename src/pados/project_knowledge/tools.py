# SPDX-License-Identifier: AGPL-3.0-only
"""The port to the tools that capability packs provide: OCR, Office reading and the pinned local model.

Core never imports a pack. A pack registers one ``KnowledgeTools`` object under the entry point group
``pados.knowledge_tools``, and ``load_tools`` finds it through the installed package metadata. Exactly one provider is
accepted, and only from the ``pados`` distribution itself: as soon as another distribution registers one, nothing is
loaded and everything behind this port answers ``KNOWLEDGE_TOOLS_REFUSED``. Its code is not imported to find that out.
Without a provider the answer is ``KNOWLEDGE_TOOLS_NOT_INSTALLED``. Text formats, PDF text and keyword search do not
use this port and keep working. The contained document worker loads the same provider for itself.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any, Final, Protocol

GROUP: Final = "pados.knowledge_tools"
DISTRIBUTION: Final = "pados"
NOT_INSTALLED: Final = "KNOWLEDGE_TOOLS_NOT_INSTALLED"
REFUSED: Final = "KNOWLEDGE_TOOLS_REFUSED"
PORT_CODES: Final = frozenset({NOT_INSTALLED, REFUSED})
TEXT_REFUSED: Final = "MODEL_WORKER_TEXT_REFUSED"  # the search model ends at this text, so it is found by its words only
OCR_NOT_INSTALLED: Final = "OCR_ENGINE_NOT_INSTALLED"


class ToolError(RuntimeError):
    """A tool that cannot be used, or that failed. Only a closed code: no content, path or engine text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class OcrSettings:
    """The operator's OCR choice. ``executable`` is empty when no engine is configured."""

    executable: str = ""
    engine_version: str = "n/a"
    tessdata_dir: str = ""
    languages: tuple[str, ...] = ("eng",)
    max_seconds: float = 1800.0  # for all pages of one scanned PDF

    def refusal(self) -> str | None:
        """Why no text can be recognized with these settings, or ``None``."""
        try:
            return None if load_tools().ocr.usable(self) else OCR_NOT_INSTALLED
        except ToolError as exc:
            return exc.code

    @property
    def state(self) -> str:
        return self.refusal() or "CONFIGURED"


@dataclass(frozen=True)
class PageText:
    """The recognized text of one page, line by line."""

    page: int
    text: str
    fonts_missing: bool = False  # it gave no text and names a font that is neither in the file nor among those that the reader can use


class OcrReader(Protocol):
    """Recognition in a contained process. A failure is ``OCR_FAILED``, ``OCR_LANGUAGE_NOT_INSTALLED``,
    ``OCR_RASTER_ENGINE_NOT_INSTALLED`` or ``KNOWLEDGE_DISK_FULL``."""

    def usable(self, settings: OcrSettings) -> bool: ...

    def image(self, data: bytes, settings: OcrSettings) -> tuple[PageText, ...]: ...

    def pdf_pages(self, data: bytes, pages: Sequence[int], settings: OcrSettings,
                  before_page: Callable[[int], None]) -> tuple[PageText, ...]:
        """``before_page`` is called with the number of each page and ends the work by raising."""


class OfficeReader(Protocol):
    """Word, Excel and CSV bytes to positioned text. It is only called inside the contained document worker."""

    def read(self, data: bytes, media_type: str) -> dict[str, Any]: ...


class DrawingReader(Protocol):
    """DXF bytes to ``title``, ``warnings`` and ``passages`` (anchor, text, source). Only called inside the worker."""

    def read(self, data: bytes) -> dict[str, Any]: ...


class LocalModel(Protocol):
    """One pinned embedding model on this computer."""

    def unavailable(self) -> str | None: ...

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...

    def embed_query(self, text: str) -> tuple[float, ...]: ...


@dataclass(frozen=True)
class ComponentPart:
    """One pinned download: the engine's packages and the model's files."""

    kind: str  # ENGINE or MODEL
    name: str
    version: str
    license: str
    url: str
    bytes: int
    sha256: str


@dataclass(frozen=True)
class ComponentStatus:
    """What semantic search needs on this computer. ``reason`` is ``None`` when it is ready to use."""

    model: str
    reason: str | None
    engine: str  # INSTALLED, NOT_INSTALLED, PROVIDED_BY_ENVIRONMENT or a refusal code
    files: str  # the model files: INSTALLED or a refusal code
    folder: str
    download_bytes: int  # still to download
    unfinished_bytes: int  # already here from an attempt that was interrupted
    installed_bytes: int  # on disk after the installation
    parts: tuple[ComponentPart, ...]
    room_bytes: int = 0  # free space the installation asks for, with the part that is never filled


# name of the file, bytes so far, all bytes
Progress = Callable[[str, int, int], None]


class SemanticComponent(Protocol):
    """The optional download behind semantic search. Only an explicit action of a person may call ``install``."""

    def status(self) -> ComponentStatus: ...

    def install(self, *, source: Path | None, progress: Progress) -> None: ...

    def remove(self) -> None: ...


class LocalModels(Protocol):
    def root(self) -> Path: ...

    def embedder(self, pin_id: str) -> LocalModel: ...

    def component(self) -> SemanticComponent: ...


@dataclass(frozen=True)
class KnowledgeTools:
    """What a provider registers."""

    ocr: OcrReader
    office: OfficeReader
    drawings: DrawingReader
    models: LocalModels


def _providers() -> tuple[EntryPoint, ...]:
    return tuple(entry_points(group=GROUP))


def _is_own(provider: EntryPoint) -> bool:
    name = provider.dist.name if provider.dist is not None else ""
    return (re.sub(r"[-_.]+", "-", name).lower() == DISTRIBUTION
            and provider.module.partition(".")[0] == DISTRIBUTION)


@cache  # a refusal is not cached: the next call looks again
def load_tools() -> KnowledgeTools:
    """The one accepted provider, or ``ToolError`` with a code of ``PORT_CODES``."""
    found = _providers()
    if not found:
        raise ToolError(NOT_INSTALLED)
    if len(found) != 1 or not _is_own(found[0]):
        raise ToolError(REFUSED)
    try:
        tools = found[0].load()
    except (ImportError, AttributeError):
        raise ToolError(NOT_INSTALLED) from None
    if not isinstance(tools, KnowledgeTools):
        raise ToolError(REFUSED)
    return tools
