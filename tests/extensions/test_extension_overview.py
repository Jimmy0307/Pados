from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.config import Settings
from pados.extensions.overview import register_extension_routes
from pados.mcp_gateway.registry import ServerStore
from pados.mcp_server.clients import ClientStore

PROJECT = "11111111-1111-4111-8111-111111111111"


def _client(directory: Path) -> TestClient:
    app = FastAPI()
    settings = Settings().model_copy(update={"extensions_dir": str(directory)})
    register_extension_routes(app, settings, control_auth=Depends(lambda: None))
    return TestClient(app)


def test_nothing_set_up_is_an_empty_page(tmp_path: Path) -> None:
    found = _client(tmp_path / "none").get("/control/extensions").json()
    assert found["clients"] == {"code": None, "items": []}
    assert [item["state"] for item in found["runtimes"]["items"]] == ["NOT_CONFIGURED", "NOT_CONFIGURED"]
    assert not (tmp_path / "none").exists()  # reading makes nothing


def test_the_browser_gets_states_but_no_digest_folder_or_argument(tmp_path: Path) -> None:
    client, token = ClientStore(tmp_path).add("claude-code", (PROJECT,))
    ServerStore(tmp_path).add("local", project_ids=(PROJECT,), command=(sys.executable, "--private-argument"))
    text = _client(tmp_path).get("/control/extensions").text
    for hidden in (token, client.token_sha256, "private-argument", str(Path(sys.executable).parent.name) + "\\\\"):
        assert hidden not in text
    found = json.loads(text)
    assert found["clients"]["items"][0]["state"] == "ACTIVE" and found["servers"]["items"][0]["where"].startswith("python")


def test_a_damaged_file_closes_only_its_part(tmp_path: Path) -> None:
    ClientStore(tmp_path).add("claude-code", (PROJECT,))
    (tmp_path / "skills.json").write_text("{", encoding="utf-8")
    found = _client(tmp_path).get("/control/extensions").json()
    assert found["skills"] == {"code": "SKILLS_INVALID", "items": []} and len(found["clients"]["items"]) == 1
