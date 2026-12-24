# SPDX-License-Identifier: AGPL-3.0-only
"""The document formats a project accepts: name, extensions, size ceiling and the check that the bytes agree.

A file is refused when its content plainly is another format (a ZIP named ``.txt``). The media type a browser sends is
not used: it is only a guess from the same extension.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.parsers import DOCX, PPTX, XLSX

MIB = 1024 * 1024
MAX_FILE_NAME = 200
_ZIP, _PDF, _PNG, _JPEG = b"PK\x03\x04", b"%PDF-", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"
_TIFF = (b"II*\x00", b"MM\x00*")
_BINARY = (_ZIP, _PDF, _PNG, _JPEG, *_TIFF, b"\xd0\xcf\x11\xe0", b"MZ", b"\x7fELF", b"\x1f\x8b", b"GIF8", b"Rar!")


DXF: Final = "application/dxf"

@dataclass(frozen=True)
class Format:
    kind: str
    label: str
    media_type: str
    extensions: tuple[str, ...]
    max_bytes: int
    anchor: str
    magic: tuple[bytes, ...] = ()

    @property
    def needs_ocr(self) -> bool:
        return self.media_type.startswith("image/")


FORMATS: Final[tuple[Format, ...]] = (
    Format("pdf", "PDF", "application/pdf", (".pdf",), 50 * MIB, "page", (_PDF,)),
    Format("markdown", "Markdown", "text/markdown", (".md", ".markdown"), 10 * MIB, "lines"),
    Format("text", "Text", "text/plain", (".txt",), 10 * MIB, "lines"),
    Format("html", "HTML", "text/html", (".html", ".htm"), 10 * MIB, "lines"),
    Format("docx", "Word", DOCX, (".docx",), 50 * MIB, "blocks", (_ZIP,)),
    Format("pptx", "PowerPoint", PPTX, (".pptx",), 50 * MIB, "slide", (_ZIP,)),
    Format("xlsx", "Excel", XLSX, (".xlsx",), 50 * MIB, "cells", (_ZIP,)),
    Format("csv", "CSV", "text/csv", (".csv", ".tsv"), 20 * MIB, "cells"),
    Format("json", "JSON", "application/json", (".json",), 10 * MIB, "json"),
    Format("dxf", "DXF", DXF, (".dxf",), 50 * MIB, "drawing"),
    Format("png", "PNG", "image/png", (".png",), 25 * MIB, "page", (_PNG,)),
    Format("jpeg", "JPEG", "image/jpeg", (".jpg", ".jpeg"), 25 * MIB, "page", (_JPEG,)),
    Format("tiff", "TIFF", "image/tiff", (".tif", ".tiff"), 25 * MIB, "page", _TIFF),
)
# Drawings that people try to import and that no reader here can open: the refusal says what to do instead.
_DWG: Final = "KNOWLEDGE_DWG_NOT_READ"
_NOT_READ: Final = MappingProxyType({".dwg": _DWG, ".dwt": _DWG, ".step": "KNOWLEDGE_STEP_NOT_READ", ".stp": "KNOWLEDGE_STEP_NOT_READ"})
_BY_EXTENSION: Final = MappingProxyType({extension: item for item in FORMATS for extension in item.extensions})


def safe_file_name(name: str) -> str:
    """The name as shown to people. It is never used as a path; it still may not look like one."""
    cleaned = unicodedata.normalize("NFC", name).strip()
    if (not cleaned or len(cleaned) > MAX_FILE_NAME or cleaned in {".", ".."} or any(c in cleaned for c in "/\\:")
            or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in cleaned)):
        raise KnowledgeError("KNOWLEDGE_FILE_NAME_INVALID")
    return cleaned


def format_of(file_name: str) -> Format:
    dot = file_name.rfind(".")
    extension = file_name[dot:].lower() if dot > 0 else ""
    found = _BY_EXTENSION.get(extension)
    if found is None:
        raise KnowledgeError(_NOT_READ.get(extension, "KNOWLEDGE_FORMAT_UNSUPPORTED"))
    return found


def format_label(file_name: str) -> str:
    """From the project's own file name: how another project read the same bytes is not this project's business."""
    try:
        return format_of(file_name).label
    except KnowledgeError:
        return "PDF"  # the operator import accepts PDF only and keeps whatever name the file had


def check_content(item: Format, head: bytes) -> None:
    """``head`` is the first bytes of the file. PDF allows leading bytes before its header, so it is searched."""
    if item.kind == "dxf" and head[:2] == b"AC" and head[2:6].isdigit():
        raise KnowledgeError(_DWG)  # a DWG that was only given another name
    if item.kind == "pdf":
        agrees = _PDF in head[:1024]
    elif item.magic:
        agrees = head.startswith(item.magic)
    else:
        agrees = not head.startswith(_BINARY)
    if not agrees:
        raise KnowledgeError("KNOWLEDGE_CONTENT_MISMATCH")
