# SPDX-License-Identifier: AGPL-3.0-only
"""Surfaces that ask for no credential answer this computer only, also when another name points at it."""
from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from pados.local_request import is_local_request
from pados.web import service as web_service
from tests.identity.conftest import make_harness  # noqa: F401 - fixture
from tests.identity.identity_support import ORIGIN, TOKEN_HEADERS, Harness

PROJECT = "00000000-0000-0000-0000-000000000001"
CONTENT = (f"/api/projects/{PROJECT}/corpus/documents", f"/api/corpus/documents/{PROJECT}?project_id={PROJECT}",
           f"/api/corpus/documents/{PROJECT}/versions?project_id={PROJECT}",
           f"/api/corpus/documents/{PROJECT}/pages/1?project_id={PROJECT}", f"/api/corpus/evidence/{PROJECT}?project_id={PROJECT}")


def _request(peer: str | None, host: str | None) -> Request:
    headers = [] if host is None else [(b"host", host.encode())]
    return Request({"type": "http", "headers": headers, "client": (peer, 1) if peer else None})


@pytest.mark.parametrize(("peer", "host", "expected"), [
    ("127.0.0.1", "127.0.0.1:8088", True), ("127.0.0.1", "LOCALHOST:5173", True), ("::1", "[::1]:8088", True),
    ("testclient", "testserver", True),
    ("127.0.0.1", "rebound.example:8088", False), ("127.0.0.1", "127.0.0.1.rebound.example", False),
    ("127.0.0.1", "testserver", False), ("127.0.0.1", "", False), ("127.0.0.1", None, False),
    ("127.0.0.1", "[::1", False), ("192.0.2.7", "127.0.0.1", False), (None, "127.0.0.1", False)])
def test_peer_and_host_must_both_be_this_computer(peer: str | None, host: str | None, expected: bool) -> None:
    assert is_local_request(_request(peer, host)) is expected


@pytest.mark.parametrize("path", ["/api/projects", "/api/system", "/api/memories", "/api/runtime", "/api/mission-control",
                                  "/api/graph/workspaces", "/api/database/tables"])
def test_a_rebound_host_name_is_refused_everywhere(make_harness: Callable[..., Harness], path: str) -> None:  # noqa: F811
    client = TestClient(make_harness(PADOS_DB_PORT="1").app, raise_server_exceptions=False)
    assert client.get(path, headers={"Host": "rebound.example:8088"}).status_code == 403


def test_document_text_needs_the_token_or_a_paired_browser(make_harness: Callable[..., Harness],  # noqa: F811
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.corpus import operator

    for name in ("list_documents", "get_document", "get_document_page", "get_evidence", "search"):
        monkeypatch.setattr(operator, name, lambda *_a, **_k: {"status": "ok"})
    harness = make_harness(PADOS_DB_PORT="1")
    stranger, paired = (TestClient(harness.app, raise_server_exceptions=False) for _ in range(2))
    csrf = str(harness.pair(paired, harness.mint(paired)).json()["csrf_token"])
    search, body = f"/api/projects/{PROJECT}/corpus/search", {"query": "x"}
    for path in CONTENT:
        assert stranger.get(path).status_code == 403, path
        assert stranger.get(path, headers=TOKEN_HEADERS).status_code == 200, path
        assert paired.get(path).status_code == 200, path
    assert stranger.post(search, json=body).status_code == 403
    assert paired.post(search, json=body, headers={"Origin": ORIGIN}).status_code == 403
    assert paired.post(search, json=body, headers={"Origin": ORIGIN, "X-PADOS-CSRF": csrf}).status_code == 200


@pytest.mark.parametrize("table", ["chat_conversations", "chat_messages", "identity_audit_events"])
def test_the_table_explorer_never_shows_conversations_or_sign_ins(monkeypatch: pytest.MonkeyPatch, table: str) -> None:
    monkeypatch.setattr(web_service, "_public_tables", lambda _engine: {table})
    with pytest.raises(web_service.UnknownTableError, match="protected"):
        web_service._reflect_table(None, "public", table)  # type: ignore[arg-type]
