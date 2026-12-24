# SPDX-License-Identifier: AGPL-3.0-only
"""The HTTP side of keeping a collection: confirmations, bounds of a listing, and what reaches the library. No database."""
from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.enterprise.classification import DataClassification
from pados.operability.http import install_operability
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.folders import MAX_FILES
from pados.project_knowledge.library_routes import register_library_routes

PROJECT = str(uuid4())
BASE = f"/control/projects/{PROJECT}/knowledge"
FILE = {"path": "a.md", "size": 1, "sha256": "a" * 64}


class RecordingLibrary:
    """Answers every call with ``answer`` and remembers it."""

    def __init__(self) -> None:
        self.answer: Any = {}
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def call(*args: Any, **options: Any) -> Any:
            self.calls.append((name, args, options))
            if isinstance(self.answer, KnowledgeError):
                raise self.answer
            return self.answer

        return call


@pytest.fixture
def library() -> RecordingLibrary:
    return RecordingLibrary()


@pytest.fixture
def client(library: RecordingLibrary) -> TestClient:
    app = FastAPI()
    knowledge: Any = SimpleNamespace(library=library, document=lambda project, document: {"id": document})
    register_library_routes(app, knowledge, Depends(lambda: None))
    install_operability(app, component="test")
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(("path", "body"), [
    ("originals/delete", {"confirm": False}),
    ("versions/cleanup", {"confirm": False, "keep": 1, "older_than_days": 0, "confirmation": "c" * 64}),
])
def test_stored_content_goes_only_after_a_confirmation(client: TestClient, library: RecordingLibrary, path: str,
                                                       body: dict[str, Any]) -> None:
    refused = client.post(f"{BASE}/{path}", json=body)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "KNOWLEDGE_CONFIRMATION_REQUIRED")
    assert client.post(f"{BASE}/{path}", json={key: value for key, value in body.items() if key != "confirm"}).status_code == 422
    assert library.calls == []
    assert client.post(f"{BASE}/{path}", json={**body, "confirm": True}).status_code == 200
    assert len(library.calls) == 1


@pytest.mark.parametrize("listing", [
    {"folder": "Papers", "files": []},
    {"folder": "Papers", "files": [FILE] * (MAX_FILES + 1)},
    {"folder": "", "files": [FILE]},
    {"folder": "Papers", "files": [{**FILE, "sha256": "A" * 64}]},
    {"folder": "Papers", "files": [{**FILE, "size": -1}]},
    {"folder": "Papers", "files": [{**FILE, "document_id": str(uuid4())}]},
])
def test_a_listing_outside_the_bounds_never_reaches_the_library(client: TestClient, library: RecordingLibrary,
                                                                listing: dict[str, Any]) -> None:
    for path in ("folder/plan", "folder/links"):
        assert client.post(f"{BASE}/{path}", json=listing).status_code == 422
    assert library.calls == []


def test_an_original_is_sent_as_a_download_that_no_page_can_run(client: TestClient, library: RecordingLibrary) -> None:
    library.answer = ("計畫.html", "text/html", "d" * 64, b"<script>alert(1)</script>")
    answer = client.get(f"{BASE}/documents/{uuid4()}/versions/1/original")
    assert answer.status_code == 200 and answer.content == b"<script>alert(1)</script>"
    assert answer.headers["content-disposition"].startswith("attachment")
    assert answer.headers["x-content-type-options"] == "nosniff"


def test_a_level_must_be_chosen_to_give_a_document_to_a_project(client: TestClient, library: RecordingLibrary) -> None:
    document = str(uuid4())
    assert client.post(f"{BASE}/unlinked/{document}/link", json={}).status_code == 422
    assert client.post(f"{BASE}/unlinked/not-an-id/link", json={"classification": "INTERNAL"}).status_code == 422
    library.answer = "linked"
    answer = client.post(f"{BASE}/unlinked/{document}/link", json={"classification": "INTERNAL"})
    assert answer.json()["document_id"] == "linked"
    assert library.calls[0][1] == (PROJECT, document, DataClassification.INTERNAL)


def test_a_failed_search_for_references_is_told_as_it_is(client: TestClient, library: RecordingLibrary) -> None:
    library.answer = KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
    answer = client.get(f"{BASE}/versions/cleanup", params={"keep": 1, "older_than_days": 30})
    assert answer.json()["error"]["code"] == "KNOWLEDGE_REFERENCES_UNKNOWN" and answer.status_code >= 500
    assert client.get(f"{BASE}/versions/cleanup", params={"keep": 0}).status_code == 422
