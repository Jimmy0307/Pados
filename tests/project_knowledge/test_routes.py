# SPDX-License-Identifier: AGPL-3.0-only
"""The HTTP side: authorization, error envelopes, the not-configured answer and request schemas. No database."""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from pados.config import get_settings
from pados.enterprise.classification import DataClassification
from pados.install.database import LaneState, LaneStatus
from pados.operability.http import install_operability
from pados.project_knowledge import availability
from pados.project_knowledge.errors import CODES, KnowledgeError
from pados.project_knowledge.routes import register_knowledge_routes
from pados.project_knowledge.service import ImportRequest, KnowledgeService

PROJECT = str(uuid4())
BASE = f"/control/projects/{PROJECT}/knowledge"
OPERATOR = {"X-PADOS-Control-Token": "t"}


class Recorder(KnowledgeService):
    """Answers with the call it received, or raises ``error``."""

    def __init__(self) -> None:
        self.error: KnowledgeError | None = None
        self.calls: list[tuple[str, Any]] = []

    def _answer(self, name: str, detail: Any) -> dict[str, Any]:
        self.calls.append((name, detail))
        if self.error:
            raise self.error
        return {"id": "x"}

    def document(self, project_id: str, document_id: str) -> dict[str, Any]:
        return self._answer("document", (project_id, document_id))

    def classify(self, project_id: str, document_id: str, level: DataClassification, *, actor: str,
                 may_lower: bool) -> dict[str, Any]:
        return self._answer("classify", (level, actor, may_lower))

    def remove(self, project_id: str, document_id: str, *, confirmation: str, actor: str) -> dict[str, Any]:
        return self._answer("remove", (document_id, confirmation, actor))

    async def start_import(self, project_id: str, request: ImportRequest, stream: AsyncIterator[bytes]) -> dict[str, Any]:
        return self._answer("import", (request, b"".join([block async for block in stream])))


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def client(recorder: Recorder) -> TestClient:
    def auth(x_pados_control_token: str | None = Header(default=None)) -> None:
        if x_pados_control_token not in (None, "t"):
            raise HTTPException(status_code=401, detail="invalid control token")

    app = FastAPI()
    register_knowledge_routes(app, get_settings(), control_auth=Depends(auth), service=recorder)
    install_operability(app, component="test")
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("code", sorted(CODES))
def test_every_code_becomes_a_valid_error_envelope(client: TestClient, recorder: Recorder, code: str) -> None:
    recorder.error = KnowledgeError(code)
    answer = client.get(f"{BASE}/documents/{uuid4()}")
    error = answer.json()["error"]
    assert (answer.status_code, error["code"], error["write_occurred"]) == (CODES[code][0], code, "NO")
    assert error["retryable"] is (CODES[code][1] and answer.status_code in (429, 500, 503))


def test_an_upload_reaches_the_service_as_the_raw_body(client: TestClient, recorder: Recorder) -> None:
    answer = client.post(f"{BASE}/imports", params={"file_name": "報告.md", "classification": "RESTRICTED"},
                         content=b"abc", headers=OPERATOR)
    assert answer.status_code == 202
    request, body = recorder.calls[0][1]
    assert body == b"abc" and request == ImportRequest("報告.md", "operator:control-token",
                                                       classification=DataClassification.RESTRICTED)


def test_an_upload_names_the_digest_that_was_previewed(client: TestClient, recorder: Recorder) -> None:
    query = {"file_name": "a.md", "folder": "F", "folder_path": "a.md"}
    assert client.post(f"{BASE}/imports", params={**query, "sha256": "ab" * 32}, content=b"x").status_code == 202
    assert recorder.calls[0][1][0].sha256 == "ab" * 32
    assert client.post(f"{BASE}/imports", params={**query, "sha256": "AB"}, content=b"x").status_code == 422


def test_only_the_control_token_may_lower_a_level(client: TestClient, recorder: Recorder) -> None:
    for headers, expected in ((OPERATOR, True), ({}, False)):
        client.post(f"{BASE}/documents/{uuid4()}/classification", json={"classification": "PUBLIC"}, headers=headers)
        assert recorder.calls[-1][1][2] is expected


def test_removal_needs_an_explicit_confirmation(client: TestClient, recorder: Recorder) -> None:
    url = f"{BASE}/documents/{uuid4()}/remove"
    refused = client.post(url, json={"confirm": False, "confirmation": "0" * 64}, headers=OPERATOR)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "KNOWLEDGE_CONFIRMATION_REQUIRED")
    assert client.post(url, json={"confirm": True}, headers=OPERATOR).status_code == 422
    assert recorder.calls == []
    assert client.post(url, json={"confirm": True, "confirmation": "0" * 64}, headers=OPERATOR).status_code == 200


def test_unknown_fields_and_types_are_refused(client: TestClient) -> None:
    pair = {"left_document_id": str(uuid4()), "right_document_id": str(uuid4())}
    for path, body in (("relationships", {**pair, "type": "PROVES"}), ("search", {"query": "a", "all_projects": True}),
                       ("relationships", {**pair, "type": "RELATED", "status": "CONFIRMED"}), ("search", {"query": ""})):
        assert client.post(f"{BASE}/{path}", json=body, headers=OPERATOR).status_code == 422


@pytest.mark.parametrize(("state", "ready", "command"), [
    (LaneState.CURRENT, True, None),
    (LaneState.DATABASE_MISSING, False, "python -m pados.install migrate --create-databases"),
    (LaneState.UPGRADE_AVAILABLE, False, "python -m pados.install migrate"),
    (LaneState.UNREACHABLE, False, None),
])
def test_availability_names_the_reason_and_the_next_step(
        monkeypatch: pytest.MonkeyPatch, state: LaneState, ready: bool, command: str | None) -> None:
    monkeypatch.setattr(availability, "lane_status", lambda _settings, lane: LaneStatus(
        lane.name, lane.database, lane.target_revision, state))
    view = availability.availability(get_settings()).view()
    assert (view["state"] == "READY", view["reason"], view["command"]) == (ready, state.value, command)
