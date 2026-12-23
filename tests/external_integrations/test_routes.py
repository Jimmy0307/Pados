# SPDX-License-Identifier: AGPL-3.0-only
"""``GET /control/integrations`` over HTTP: who may read it, and that nothing can be written through it."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.identity.conftest import make_harness  # noqa: F401 - fixture
from tests.identity.identity_support import ORIGIN, TOKEN_HEADERS, Harness

PATH = "/control/integrations"


@pytest.fixture
def world(make_harness: Callable[..., Harness], tmp_path: Path) -> Harness:  # noqa: F811
    return make_harness(PADOS_PROVIDERS_SETUP=str(tmp_path / "providers.json"), PADOS_REMOTE_CONFIG="",
                        PADOS_IDENTITY_OIDC_CONFIG="", PADOS_IDENTITY_ACTORS_CONFIG="",
                        PADOS_KNOWLEDGE_MALWARE_SCANNER="")


def test_the_control_token_and_a_paired_browser_read_it_and_nobody_else(world: Harness) -> None:
    assert TestClient(world.app).get(PATH).status_code == 403
    assert TestClient(world.app).get(PATH, headers={"X-PADOS-Control-Token": "wrong"}).status_code == 403
    body = TestClient(world.app).get(PATH, headers=TOKEN_HEADERS).json()
    assert body["status"] == "ok" and len(body["integrations"]) == 7
    browser = TestClient(world.app)
    world.paired(browser)
    assert browser.get(PATH).json() == body


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_nothing_can_be_written(world: Harness, method: str) -> None:
    browser = TestClient(world.app)
    csrf = str(world.paired(browser)["csrf_token"])
    headers = {"Origin": ORIGIN, "X-PADOS-CSRF": csrf, "Sec-Fetch-Site": "same-origin"}
    assert browser.request(method, PATH, headers=headers, json={}).status_code in {403, 405}
    assert TestClient(world.app).request(method, PATH, headers=TOKEN_HEADERS, json={}).status_code == 405
