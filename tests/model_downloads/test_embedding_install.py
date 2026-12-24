# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the component fixtures are imported by name and requested as test parameters
"""The model behind search by meaning, installed from the page: the real component against SIMULATED hosts."""
from __future__ import annotations

import shutil
import threading
import time
from collections import namedtuple
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.config import Settings
from pados.connectivity.storage import atomic_write_json, read_json, store_lock
from pados.model_downloads import embedding as module
from pados.model_downloads.embedding import EmbeddingInstall
from pados.model_downloads.routes import EMBEDDING, register_download_routes
from pados.model_downloads.service import PLACE
from pados.packs.document_intelligence.embedding_component import EmbeddingComponent
from pados.project_knowledge.tools import ToolError
from tests.packs.document_intelligence.test_embedding_component import WEIGHTS, Host, component, host  # noqa: F401

Desk = tuple[EmbeddingInstall, TestClient]


@pytest.fixture
def desk(tmp_path: Path, component: EmbeddingComponent, monkeypatch: pytest.MonkeyPatch) -> Desk:
    monkeypatch.setattr(module, "BEAT_SECONDS", 0.0)
    settings = Settings(PADOS_PROVIDERS_SETUP=str(tmp_path / "own" / "providers.json"))
    made, app = EmbeddingInstall(settings, component=lambda: component), FastAPI()
    register_download_routes(app, settings, control_auth=Depends(lambda: None), embedding=made)
    return made, TestClient(app)


def _view(desk: Desk) -> dict[str, Any]:
    return dict(desk[1].get(EMBEDDING).json()["embedding"])


def _start(desk: Desk, **change: Any) -> Any:
    return desk[1].post(EMBEDDING + "/install", json={"offer_id": _view(desk)["offer"]["offer_id"], "accept_licenses": True, **change})


def _until(desk: Desk, *states: str) -> dict[str, Any]:
    for _ in range(500):
        found = _view(desk)["install"]
        if found and found["state"] in states:
            return dict(found)
        time.sleep(0.02)
    raise AssertionError(found)


def test_the_page_sees_source_size_licence_and_hash_and_no_folder(desk: Desk, host: Host, tmp_path: Path) -> None:
    found = _view(desk)
    assert found["state"] == "ENGINE_NOT_INSTALLED" and found["install"] is None
    weights = next(part for part in found["offer"]["parts"] if part["name"] == "onnx/model.onnx")
    assert (weights["bytes"], weights["license"], len(weights["sha256"])) == (len(WEIGHTS), "MIT", 64)
    assert weights["source"].startswith("https://huggingface.co/") and found["offer"]["disk"]["enough"] is True
    assert str(tmp_path) not in str(found) and tmp_path.name not in str(found) and host.requests == []


def test_an_installation_runs_and_is_ready_without_a_restart(desk: Desk, component: EmbeddingComponent) -> None:
    started = _start(desk)
    assert started.status_code == 200 and started.json()["install"]["state"] == "RUNNING"
    done = _until(desk, "DONE", "FAILED")
    assert (done["state"], done["code"], done["done_bytes"]) == ("DONE", None, done["size_bytes"])
    assert _view(desk)["state"] == "INSTALLED" and component.status().reason is None
    assert _start(desk).json()["detail"] == "COMPONENT_ALREADY_INSTALLED"


@pytest.mark.parametrize("change", [{"offer_id": "0" * 64}, {"accept_licenses": False}, {"offer_id": "x"}, {"source": "C:/x"},
                                    {"url": "https://example.com/x"}, {"accept_licenses": None}])
def test_nothing_starts_without_the_shown_files_and_the_licences_or_with_a_path(desk: Desk, host: Host, change: dict[str, Any]) -> None:
    refused = _start(desk, **change)
    assert refused.status_code in {409, 422} and host.requests == [] and _view(desk)["install"] is None


def test_a_full_disk_is_refused_before_anything_is_fetched(desk: Desk, host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(10, 9, 1))
    assert _view(desk)["offer"]["disk"]["enough"] is False
    refused = _start(desk)
    assert (refused.status_code, refused.json()["detail"]) == (507, "COMPONENT_DISK_FULL") and host.requests == []


def test_a_broken_connection_is_told_and_the_next_start_goes_on(desk: Desk, host: Host) -> None:
    host.cut = 40
    assert _start(desk).status_code == 200
    failed = _until(desk, "DONE", "FAILED")
    assert (failed["state"], failed["code"]) == ("FAILED", "DOWNLOAD_INTERRUPTED")
    assert _view(desk)["offer"]["unfinished_bytes"] == 40
    assert _start(desk).status_code == 200 and _until(desk, "DONE", "FAILED")["state"] == "DONE"
    assert "bytes=40-" in {request.headers.get("range") for request in host.requests}


def test_changed_bytes_are_refused_and_not_kept(desk: Desk, host: Host, component: EmbeddingComponent) -> None:
    host.files["model.onnx"] = b"x" * len(WEIGHTS)
    _start(desk)
    failed = _until(desk, "DONE", "FAILED")
    assert (failed["state"], failed["code"]) == ("FAILED", "DOWNLOAD_HASH_MISMATCH")
    assert not component.model_folder.exists() and not list(component.root.glob("new-*"))
    assert not [path for path in component.root.rglob("*.part") if path.read_bytes().startswith(b"xxx")]


def _blocked(component: EmbeddingComponent, monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """The installation waits after its first bytes until the event is set, then says that more bytes came."""
    go, real = threading.Event(), component.install

    def install(*, source: Path | None, progress: Any) -> None:
        progress("engine.whl", 1, 10)
        go.wait(20)
        progress("engine.whl", 2, 10)
        real(source=source, progress=progress)

    monkeypatch.setattr(component, "install", install)
    return go


def test_it_can_be_cancelled_and_only_one_download_runs(desk: Desk, component: EmbeddingComponent, monkeypatch: pytest.MonkeyPatch) -> None:
    assert desk[1].post(EMBEDDING + "/cancel").json()["detail"] == "DOWNLOAD_NOT_RUNNING"
    go = _blocked(component, monkeypatch)
    assert _start(desk).status_code == 200
    assert _start(desk).json()["detail"] == "DOWNLOAD_ALREADY_RUNNING"
    assert desk[1].post(EMBEDDING + "/cancel").json()["install"]["state"] == "RUNNING"
    go.set()
    assert _until(desk, "CANCELLED", "DONE", "FAILED")["state"] == "CANCELLED"
    assert component.status().reason is not None
    assert _start(desk).status_code == 200 and _until(desk, "DONE", "FAILED")["state"] == "DONE"


def test_a_model_download_and_this_one_never_run_together(desk: Desk) -> None:
    with store_lock(desk[0].folder / PLACE):
        assert _start(desk).json()["detail"] == "DOWNLOAD_ALREADY_RUNNING"


def test_an_installation_whose_server_ended_is_shown_as_interrupted(desk: Desk) -> None:
    _start(desk)
    _until(desk, "DONE")
    record = desk[0].folder / "embedding-install.state"
    atomic_write_json(record, {**read_json(record), "state": "RUNNING"})
    assert _view(desk)["install"]["state"] == "INTERRUPTED"


def test_without_the_tools_the_page_is_told_why(tmp_path: Path) -> None:
    def missing() -> Any:
        raise ToolError("KNOWLEDGE_TOOLS_NOT_INSTALLED")

    made = EmbeddingInstall(Settings(PADOS_PROVIDERS_SETUP=str(tmp_path / "providers.json")), component=missing)
    assert made.view() == {"state": "KNOWLEDGE_TOOLS_NOT_INSTALLED", "offer": None, "install": None}
