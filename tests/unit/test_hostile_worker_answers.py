# SPDX-License-Identifier: AGPL-3.0-only
"""Whatever a taken-over document worker answers, PADOS says it with one of its codes."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from pados.capability.adapter import CapabilityAdapterError
from pados.corpus import pdf_isolation
from pados.packs.ocr import _isolated, raster
from pados.project_knowledge import extraction
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import format_of

NESTED = b"[" * 200_000
DEEP = b'{"code":' + b"[" * 900 + b"]" * 900 + b"}"
ANSWERS = [NESTED, DEEP, b"", b"\xff", b"[]", b"3", json.dumps({"code": {}}).encode(), json.dumps({"units": 5}).encode(),
           json.dumps({"units": [[{"kind": "row"}, None, "a", None]], "warnings": 5}).encode(),
           json.dumps({"units": [[{"kind": "row"}, None, "a", None]], "warnings": [{}]}).encode()]


def _says(monkeypatch: pytest.MonkeyPatch, module: object, answer: bytes) -> None:
    monkeypatch.setattr(module, "run_bounded", lambda *_, **__: SimpleNamespace(returncode=0, stdout=answer))


@pytest.mark.parametrize("answer", ANSWERS, ids=range(len(ANSWERS)))
def test_the_reader_of_documents(answer: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    _says(monkeypatch, extraction, answer)
    with pytest.raises(KnowledgeError) as told:
        extraction._document(format_of("a.csv"), b"a")
    assert told.value.code == "KNOWLEDGE_PROCESSING_FAILED"


@pytest.mark.parametrize("answer", ANSWERS, ids=range(len(ANSWERS)))
def test_the_page_renderer(answer: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    _says(monkeypatch, raster, answer + b"\n")
    monkeypatch.setattr(raster, "isolation_unavailable_reason", lambda: None)
    with pytest.raises(CapabilityAdapterError, match="^RASTER_FAILED"):
        raster.render_page_png(b"%PDF-1.4", 1)


@pytest.mark.parametrize("answer", ANSWERS, ids=range(len(ANSWERS)))
def test_the_readers_of_pdf(answer: bytes) -> None:
    assert pdf_isolation._decode(answer).code == "PDF_PARSE_WORKER_FAILED"
    _isolated._decode_reply(answer)  # nothing, or a value that its caller checks
