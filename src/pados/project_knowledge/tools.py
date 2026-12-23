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
from collections.abc import Sequence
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


class OcrReader(Protocol):
    """Recognition in a contained process. A failure is ``OCR_FAILED`` or ``OCR_RASTER_ENGINE_NOT_INSTALLED``."""

    def usable(self, settings: OcrSettings) -> bool: ...

    def image(self, data: bytes, settings: OcrSettings) -> tuple[PageText, ...]: ...

    def pdf_pages(self, data: bytes, pages: Sequence[int], settings: OcrSettings) -> tuple[PageText, ...]: ...


class OfficeReader(Protocol):
    """Word, Excel and CSV bytes to positioned text. It is only called inside the contained document worker."""

    def read(self, data: bytes, media_type: str) -> dict[str, Any]: ...


class LocalModel(Protocol):
    """One pinned embedding model on this computer."""

    def unavailable(self) -> str | None: ...

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...


class LocalModels(Protocol):
    def root(self) -> Path: ...

    def embedder(self, pin_id: str) -> LocalModel: ...


@dataclass(frozen=True)
class KnowledgeTools:
    """What a provider registers."""

    ocr: OcrReader
    office: OfficeReader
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
