# SPDX-License-Identifier: AGPL-3.0-only
"""Being on this computer is not a credential: every API route that returns or changes data needs one.

Only the probes listed in ``PUBLIC`` and the surfaces with their own sign-in answer without the control token or a
paired session, and a request that names another host is refused before any route runs (DNS rebinding).
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pados.api import app as api_app
from tests.identity.conftest import make_harness  # noqa: F401 - fixture
from tests.identity.identity_support import ORIGIN, TOKEN_HEADERS, Harness

PUBLIC = {"/health", "/health/live", "/health/ready", "/ready", "/metrics", "/control/health",
          "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
OWN_SIGN_IN = ("/identity/v1/", "/remote/v1/")
ID = "00000000-0000-0000-0000-000000000001"


def _routes(app: FastAPI) -> Iterator[tuple[str, str]]:
    for route in app.routes:
        path = getattr(route, "path", "")
        if path in PUBLIC or path.startswith(OWN_SIGN_IN):
            continue
        for method in getattr(route, "methods", None) or ():
            if method not in {"HEAD", "OPTIONS"}:
                yield method, re.sub(r"\{[^}]+\}", ID, path)


@pytest.fixture
def app_harness(make_harness: Callable[..., Harness]) -> Harness:  # noqa: F811
    return make_harness(PADOS_DB_PORT="1")


def test_no_route_outside_the_public_list_answers_without_a_credential(app_harness: Harness) -> None:
    stranger = TestClient(app_harness.app, raise_server_exceptions=False)
    routes = sorted(set(_routes(app_harness.app)))
    assert len(routes) > 150  # the inventory really found the application
    open_routes = [(method, path, status) for method, path in routes
                   if (status := stranger.request(method, path, params={"project_id": ID}).status_code) not in {401, 403}]
    assert open_routes == []


@pytest.mark.parametrize("path", ["/health", "/health/live", "/api/health", "/control/health", "/metrics", "/openapi.json",
                                  "/identity/v1/session"])
def test_a_rebound_host_name_reaches_nothing(app_harness: Harness, path: str) -> None:
    client = TestClient(app_harness.app, raise_server_exceptions=False)
    refused = client.get(path, headers={"Host": "rebound.example:8088", **TOKEN_HEADERS})
    assert refused.status_code == 403 and refused.json()["detail"] == "HOST_NOT_ALLOWED"


def test_a_host_name_the_owner_configured_as_an_origin_is_accepted(make_harness: Callable[..., Harness]) -> None:  # noqa: F811
    harness = make_harness(PADOS_DB_PORT="1", PADOS_IDENTITY_ALLOWED_ORIGINS="https://pados.example")
    client = TestClient(harness.app, raise_server_exceptions=False)
    assert client.get("/health/live", headers={"Host": "pados.example"}).status_code == 200
    assert client.get("/health/live", headers={"Host": "other.example"}).status_code == 403


def test_a_paired_browser_cannot_be_driven_by_another_page(app_harness: Harness) -> None:
    client = TestClient(app_harness.app, raise_server_exceptions=False)
    csrf = str(app_harness.paired(client)["csrf_token"])
    scan = f"/api/corpus/batches/{ID}/scan?project_id={ID}"
    assert client.post(scan).status_code == 403
    assert client.post(scan, headers={"Origin": "https://evil.example", "X-PADOS-CSRF": csrf}).status_code == 403
    assert client.post(scan, headers={"Origin": ORIGIN}).status_code == 403
    assert client.post(scan, headers={"Origin": ORIGIN, "X-PADOS-CSRF": csrf}).status_code not in {401, 403}
    assert client.get("/api/memories", headers={"Origin": "https://evil.example"}).status_code == 403


def test_the_graph_api_takes_the_control_token_only(app_harness: Harness) -> None:
    client = TestClient(app_harness.app, raise_server_exceptions=False)
    csrf = str(app_harness.paired(client)["csrf_token"])
    process = f"/api/graph/incubation/{ID}/process"
    for headers in ({}, {"Origin": ORIGIN, "X-PADOS-CSRF": csrf}, {"X-PADOS-Control-Token": "wrong"}):
        refused = client.post(process, headers=headers)
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "CONTROL_AUTH_REQUIRED"
    assert client.get("/api/graph/capabilities", headers=TOKEN_HEADERS).status_code == 200


def test_the_open_health_check_tells_nothing_about_the_database(
        app_harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """/health needs no credential, so it says only whether PADOS and its database answer."""
    monkeypatch.setattr(api_app, "check_database", lambda settings: {
        "status": "ok", "database_url": "postgresql+psycopg://someone:***@127.0.0.1:55432/private_name",
        "version": "PostgreSQL 16.4 on a named platform", "pgvector": "true"})
    answer = TestClient(app_harness.app).get("/health")
    assert answer.status_code == 200
    assert answer.json()["status"] == "ok"
    assert answer.json()["database"] == {"status": "ok", "pgvector": "true"}
