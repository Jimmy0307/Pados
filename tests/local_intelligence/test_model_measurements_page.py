# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - fixtures are imported by name and requested as test parameters
"""Measure, register and revoke from the Models page: the real benchmark against a SIMULATED Ollama over real HTTP."""
from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.cli.model import ModelCommandError, authorize_model
from pados.compute_node.line_stream import CancelToken
from pados.connectivity.storage import StoreLockTimeout, atomic_write_json, read_json, store_lock
from pados.model_measurements import ollama_store
from pados.model_measurements import service as module
from pados.model_measurements.ollama_store import models_folder
from pados.model_measurements.routes import ROOT, register_measurement_routes
from pados.model_measurements.service import ModelMeasurements
from pados.runtime_plane.capacity import reservation_book
from pados.runtime_plane.models import measurements_dir, model_rows
from pados.runtime_plane.reservations import Demand, ReservationBook
from fake_ollama import FakeOllama
from test_model_measurement import world  # noqa: F401
from test_rc2_execution_binding import make_world

PROJECT = "00000000-0000-4000-8000-000000000001"
BODY = {"provider_id": "ollama-local", "model": "qwen3:8b"}


class Page:
    """The routes over what the last diagnostics found."""

    def __init__(self, settings: Any, runtime: FakeOllama) -> None:
        self.settings, self.runtime = settings, runtime
        self.found = {"model": "qwen3:8b", "model_ref": None, "digest": runtime.digest_hex, "governance": "NOT_MEASURED",
                      "profile_id": None, "reasons": []}
        self.desk = ModelMeasurements(settings, self.rows)
        app = FastAPI()
        register_measurement_routes(app, self.desk, control_auth=Depends(lambda: None))
        self.client = TestClient(app)

    def rows(self) -> list[dict[str, Any]]:
        return model_rows(self.settings, [{
            "provider_id": "ollama-local", "kind": "ollama", "display_name": "Ollama", "enabled": True, "checked_at": None,
            "reachability": {"runtime_version": self.runtime.version}, "models": [self.found]}])

    def last(self) -> Any:
        return self.client.get(ROOT).json()["measurement"]

    def post(self, path: str = "", body: Any = None) -> Any:
        return self.client.post(ROOT + path, json=body)

    def until(self, *states: str) -> dict[str, Any]:
        """The record in one of these states. A final state is written just before the GPU and the own lock are given back:
        wait for that too, or the measurement still changes files while a test compares them."""
        for _ in range(3000):
            found = self.last()
            if found and found["state"] in states and (found["state"] == "RUNNING" or not self.desk._working()):
                return dict(found)
            time.sleep(0.02)
        raise AssertionError(found)


@pytest.fixture
def page(world: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Page]:
    settings, runtime, models = world
    monkeypatch.setenv("OLLAMA_MODELS", str(models))
    monkeypatch.setattr(module, "exclusive_session_active", lambda: False)
    yield Page(settings, runtime)


def _wait_in_benchmark(monkeypatch: pytest.MonkeyPatch, page: Page) -> threading.Event:
    """The simulated runtime holds its first answer until the event is set."""
    go, real = threading.Event(), page.runtime.answer
    monkeypatch.setattr(page.runtime, "answer", lambda body: (go.wait(30), real(body))[1])
    return go


def test_a_measurement_runs_registers_and_never_authorizes(page: Page) -> None:
    started = page.post(body=BODY)
    assert started.status_code == 200 and started.json()["measurement"]["state"] == "RUNNING"
    done = page.until("DONE", "FAILED")
    assert (done["state"], done["code"], done["phases_done"]) == ("DONE", None, done["phases"]) and done["answers"] > 10
    nodes = Path(page.settings.compute_nodes_config)
    assert not nodes.exists() and not Path(page.settings.model_catalog_path).exists()  # measured is not registered

    (row,) = page.rows()
    assert (row["next"]["step"], row["next"]["profile_id"]) == ("REGISTER", done["profile_id"])
    registered = page.post("/register", {"profile_id": done["profile_id"]})
    assert registered.status_code == 200, registered.text
    answer = registered.json()["registered"]
    assert answer["model_ref"].startswith("ollama/qwen3:8b@sha256:") and answer["earlier_permission"] == "0"
    assert Path(page.settings.model_catalog_path).exists() and not nodes.exists()  # registered is not authorized


def test_an_existing_authorization_file_is_not_touched_by_measuring_and_registering(page: Page) -> None:
    page.post(body=BODY)
    first = page.until("DONE")["profile_id"]
    ref = page.post("/register", {"profile_id": first}).json()["registered"]["model_ref"]
    authorize_model(page.settings, ref, (PROJECT,))  # what a person confirms at the terminal
    nodes = Path(page.settings.compute_nodes_config)
    before = nodes.read_bytes()
    page.post(body=BODY)
    page.until("DONE")
    catalog = Path(page.settings.model_catalog_path)
    catalog.write_bytes(catalog.read_bytes().replace(b"\r\n", b"\n") + b"\n")  # to see that a refusal writes nothing
    kept = catalog.read_bytes()
    told = page.rows()[0]["next"]
    assert told["earlier_permission"] == "1"
    # The person confirmed one project; by now it is another one. The number is the same, the permission is not.
    nodes.write_text(before.decode("utf-8").replace(PROJECT, str(uuid4())), encoding="utf-8")
    changed = {"profile_id": first, "confirmed_permission": told["earlier_permission_id"]}
    assert page.rows()[0]["next"]["earlier_permission"] == "1" and page.post("/register", changed).status_code == 409
    nodes.write_bytes(before)
    for unasked in ({"profile_id": first}, {"profile_id": first, "confirmed_permission": "0" * 16}):
        refused = page.post("/register", unasked)
        assert (refused.status_code, refused.json()["detail"]) == (409, "EARLIER_PERMISSION_NOT_CONFIRMED")
        assert catalog.read_bytes() == kept
    again = page.post("/register", {"profile_id": first, "confirmed_permission": told["earlier_permission_id"]}).json()["registered"]
    assert nodes.read_bytes() == before and again["earlier_permission"] == "1"  # it still holds, and the page is told


def test_an_earlier_permission_for_every_project_and_an_unreadable_file_are_told(page: Page) -> None:
    page.post(body=BODY)
    first = page.until("DONE")["profile_id"]
    assert page.rows()[0]["next"]["earlier_permission"] == "0"
    ref = page.post("/register", {"profile_id": first}).json()["registered"]["model_ref"]
    node = authorize_model(page.settings, ref, (PROJECT,))
    nodes = Path(page.settings.compute_nodes_config)
    nodes.write_text(nodes.read_text(encoding="utf-8").replace(node.project_ids[0], "*"), encoding="utf-8")
    assert page.rows()[0]["next"]["earlier_permission"] == "ALL"
    assert page.post("/register", {"profile_id": first, "confirmed_permission": "0" * 16}).status_code == 409
    assert page.post("/register", {"profile_id": first, "confirmed_permission": "ALL"}).status_code == 200
    nodes.write_text("{", encoding="utf-8")
    catalog = Path(page.settings.model_catalog_path).read_bytes()
    assert page.rows()[0]["next"]["earlier_permission"] is None
    assert page.post("/register", {"profile_id": first}).json()["detail"] == "MODEL_DOCUMENT_INVALID"
    assert Path(page.settings.model_catalog_path).read_bytes() == catalog
    assert page.post("/register", {"profile_id": first, "confirmed_permission": "yes"}).status_code == 422


def test_no_route_authorizes(page: Page) -> None:
    paths = {route.path for route in page.client.app.routes}  # type: ignore[attr-defined]
    assert not [path for path in paths if "authorize" in path]
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "authorize_model" not in source and "grant(" not in source


@pytest.mark.parametrize(("body", "status"), [
    ({**BODY, "model": "absent:1b"}, 404), ({**BODY, "provider_id": "nobody"}, 404), ({**BODY, "model": "../qwen3:8b"}, 404),
    ({**BODY, "provider_id": "../x"}, 422), ({**BODY, "models_dir": "C:/x"}, 422), ({**BODY, "endpoint": "http://x"}, 422),
    ({**BODY, "model": ""}, 422), ({**BODY, "model": "x" * 201}, 422), ({}, 422)])
def test_only_a_model_that_pados_found_can_be_measured(page: Page, body: dict[str, Any], status: int) -> None:
    assert page.post(body=body).status_code == status
    assert page.last() is None and page.runtime.requests == [] and not measurements_dir(page.settings).exists()


def test_a_model_that_needs_none_is_not_measured_again(page: Page) -> None:
    page.found = {**page.found, "governance": "AUTHORIZED_AND_MEASURED"}
    assert page.post(body=BODY).json()["detail"] == "MODEL_NEEDS_NO_MEASUREMENT"


def test_it_is_refused_while_other_work_uses_the_gpu(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    book = reservation_book(page.settings)
    with book.reserve(Demand("other", "m", "CHAT", hold_seconds=30), CancelToken()):
        assert page.post(body=BODY).json()["detail"] == "MEASUREMENT_NEEDS_A_FREE_GPU"
    assert book.snapshot() == () and page.last() is None
    monkeypatch.setattr(module, "exclusive_session_active", lambda: True)
    assert page.post(body=BODY).json()["detail"] == "EXCLUSIVE_SESSION_ACTIVE"
    assert page.last() is None and page.runtime.requests == []


def test_a_busy_book_is_no_other_measurement(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(*_: Any, **__: Any) -> Any:
        raise StoreLockTimeout(StoreLockTimeout.code)

    monkeypatch.setattr(ReservationBook, "reserve", locked)
    assert page.post(body=BODY).json()["detail"] == "OPERATIONAL_STORE_LOCK_TIMEOUT"
    assert page.last() is None


def test_one_at_a_time_alone_on_the_gpu_and_cancelled(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    assert page.post("/cancel").json()["detail"] == "MEASUREMENT_NOT_RUNNING"
    go = _wait_in_benchmark(monkeypatch, page)
    assert page.post(body=BODY).status_code == 200
    (ticket,) = reservation_book(page.settings).snapshot()
    assert ticket.exclusive and ticket.purpose == "MEASUREMENT"
    assert page.post(body=BODY).json()["detail"] == "MEASUREMENT_ALREADY_RUNNING"
    assert page.post("/cancel").json()["measurement"]["stopping"] is True and page.last()["stopping"] is True
    go.set()
    assert page.until("CANCELLED", "DONE", "FAILED")["state"] == "CANCELLED"
    assert list(measurements_dir(page.settings).glob("*")) == []
    for _ in range(100):  # the record is written a moment before the place is given back
        if not reservation_book(page.settings).snapshot():
            break
        time.sleep(0.02)
    assert reservation_book(page.settings).snapshot() == ()


def test_a_failed_measurement_names_its_reason_and_no_path(page: Page, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "elsewhere"))
    monkeypatch.setattr(ollama_store, "running_folders", lambda: iter(()))
    page.post(body=BODY)
    failed = page.until("FAILED", "DONE")
    assert (failed["state"], failed["code"]) == ("FAILED", "MODEL_STORE_NOT_FOUND") and tmp_path.name not in str(failed)
    monkeypatch.setattr(module, "measure", lambda *_a, **_k: (_ for _ in ()).throw(OSError(f"no {tmp_path}")))
    first = failed["started_at"]
    page.post(body=BODY)
    for _ in range(200):
        if (again := page.until("FAILED"))["started_at"] != first:
            break
    assert again["code"] == "MEASUREMENT_FAILED" and tmp_path.name not in str(again)


def test_the_folder_is_the_one_whose_manifest_has_the_digest_that_ollama_reports(
        page: Page, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, empty, old = tmp_path / "models", tmp_path / "empty", tmp_path / "old"
    digest = f"sha256:{page.runtime.digest_hex}"
    shutil.copytree(store, old)  # the same model name from an earlier time, in another folder
    for manifest in [item for item in old.rglob("*") if item.is_file() and "manifests" in item.parts[len(old.parts)]]:
        manifest.write_bytes(manifest.read_bytes() + b" ")
    assert models_folder("qwen3:8b", digest, lambda: iter([old])) is None  # OLLAMA_MODELS of PADOS itself has it
    monkeypatch.setenv("OLLAMA_MODELS", str(old))
    assert models_folder("qwen3:8b", digest, lambda: iter([empty, old, store])) == store
    assert models_folder("qwen3:8b", "sha256:" + "0" * 64, lambda: iter([old, store])) is None
    assert models_folder("absent:1b", digest, lambda: iter([store])) is None
    assert models_folder("../x", digest, lambda: iter([store])) is None
    monkeypatch.setattr(ollama_store, "running_folders", lambda: iter([old, store]))
    page.post(body=BODY)
    assert page.until("DONE", "FAILED")["state"] == "DONE"


def test_a_measurement_whose_server_ended_is_interrupted_and_can_start_again(page: Page) -> None:
    page.post(body=BODY)
    page.until("DONE")
    record = module.Path(page.settings.providers_setup_path).resolve().parent / "model-measurement.json"
    atomic_write_json(record, {**read_json(record), "state": "RUNNING"})
    with store_lock(page.desk._own):  # another program still measures
        assert page.last()["state"] == "RUNNING"
    assert page.last()["state"] == "INTERRUPTED"
    assert page.post("/cancel").json()["detail"] == "MEASUREMENT_NOT_RUNNING"


def test_only_a_folder_of_this_computer_is_taken_from_a_running_ollama(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    named = ["\\\\server\\share", "//server/share", "\\\\?\\C:\\x", "\\\\.\\C:\\x", "/\\server\\share", "\\??\\C:\\x",
             "relative/folder", "C:x", "", "a\0b", str(tmp_path)]
    running = [SimpleNamespace(info={"name": "ollama.exe"}, environ=lambda value=value: {"OLLAMA_MODELS": value}) for value in named]
    other = SimpleNamespace(info={"name": "notes.exe"}, environ=lambda: pytest.fail("another program's settings were read"))
    monkeypatch.setattr(ollama_store.psutil, "process_iter", lambda _names: iter([other, *running]))
    touched: list[str] = []
    with monkeypatch.context() as patch:
        for name in ("is_file", "exists", "stat", "resolve"):  # looking at such an address already signs in to it
            patch.setattr(Path, name, lambda item, *_a, **_k: touched.append(str(item)))
        found = list(ollama_store.running_folders())
    assert found == [Path(str(tmp_path))] and touched == []


def _broken_off(page: Page, folder: str) -> None:
    record = Path(page.settings.providers_setup_path).resolve().parent / "model-measurement.json"
    atomic_write_json(record, {**read_json(record), "state": "RUNNING", "folder": folder})


def test_only_the_part_folder_of_the_broken_off_measurement_is_removed(page: Page, tmp_path: Path) -> None:
    root = measurements_dir(page.settings)
    page.post(body=BODY)
    page.until("DONE")
    (finished,) = [item.name for item in root.iterdir()]
    assert "folder" not in page.last()
    rest, foreign = "ollama-local--qwen3_8b--20261224T010203Z", "ollama-local--qwen3_8b--20261224T020304Z"
    for name in (rest, foreign):
        (root / name / "logs").mkdir(parents=True)
    _broken_off(page, rest)
    shown = page.client.get(ROOT).json()
    assert shown["measurement"]["state"] == "INTERRUPTED" and shown["unfinished_folders"] == sorted([rest, foreign])
    assert (root / rest).exists()  # looking removes nothing
    page.runtime.version = "9.9.9"  # an update of the runtime: the model needs a new measurement
    assert page.post(body=BODY).status_code == 200
    page.until("DONE")
    assert not (root / rest).exists() and (root / foreign).exists() and (root / finished).exists()
    assert page.client.get(ROOT).json()["unfinished_folders"] == [foreign]


@pytest.mark.parametrize("name", ["..", "../keep", "keep", "ollama-local--qwen3_8b--20261224T010203Z/..", "", None])
def test_a_record_cannot_name_anything_else_for_removal(page: Page, name: str | None) -> None:
    page.post(body=BODY)
    page.until("DONE")
    before = sorted(str(item) for item in tmp_tree(page))
    keep = measurements_dir(page.settings).parent / "keep"
    keep.mkdir()
    _broken_off(page, name)  # type: ignore[arg-type]
    page.desk._remove_rest()
    assert keep.is_dir() and before == sorted(str(item) for item in tmp_tree(page) if item != keep)


def test_a_finished_measurement_is_never_removed_as_a_rest(page: Page) -> None:
    page.post(body=BODY)
    page.until("DONE")
    (finished,) = measurements_dir(page.settings).iterdir()
    _broken_off(page, finished.name)  # the program ended between the result and the last line of the record
    page.desk._remove_rest()
    assert finished.is_dir()


def tmp_tree(page: Page) -> list[Path]:
    return [item for item in measurements_dir(page.settings).parent.rglob("*") if item.suffix not in {".lock"}]


@pytest.mark.parametrize("profile_id", ["mcp-" + "0" * 64, "mcp-x", "C:/report.json", ""])
def test_only_a_finished_measurement_of_this_page_is_registered(page: Page, profile_id: str) -> None:
    assert page.post("/register", {"profile_id": profile_id}).status_code in {404, 422}
    assert not Path(page.settings.model_catalog_path).exists()


def test_revoking_takes_effect_at_the_next_call_and_only_narrows(tmp_path: Path) -> None:
    for bound in make_world(tmp_path):
        settings, ref = bound.settings(), bound.profile.artifact.model_ref
        desk = ModelMeasurements(settings, lambda: [])
        assert bound.resolve().model_ref == ref
        assert desk.revoke(ref) == {"model_ref": ref, "registrations_changed": 1}
        assert bound.refusal()[0] == "MODEL_NOT_AUTHORIZED"  # the same settings, no restart
        with pytest.raises(module.MeasurementRefused, match="MODEL_NOT_AUTHORIZED"):
            desk.revoke(ref)


def test_revoking_what_is_not_there_changes_nothing(page: Page) -> None:
    refused = page.client.post("/control/models/revoke", json={"model_ref": "ollama/x@sha256:0"})
    assert (refused.status_code, refused.json()["detail"]) == (404, "REGISTRATIONS_NOT_FOUND")
    assert not Path(page.settings.compute_nodes_config).exists()
    with pytest.raises(ModelCommandError, match="MODEL_NOT_REGISTERED"):
        authorize_model(page.settings, "ollama/x@sha256:0", (PROJECT,))
