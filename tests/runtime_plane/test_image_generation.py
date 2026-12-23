# SPDX-License-Identifier: AGPL-3.0-only
"""Pictures from an OpenAI-compatible images endpoint. The server is SIMULATED; the HTTP between them is real."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.pictures.contract import MAX_BYTES
from pados.providers.setup import ProvidersSetupStore, SetupError, parse_settings, upsert
from pados.runtime_plane import image_generation as images
from pados.runtime_plane.calls import CallFailed
from pados.runtime_plane.image_generation import Wish
from pados.runtime_plane.picture_features import features, with_sight
from pados.runtime_plane.reservations import ReservationBook
from pados.runtime_plane.vision import VisionBook
from tests.pictures.picture_samples import PLACE, jpeg, png
from tests.runtime_plane.fake_image_server import FakeImageServer

PUBLIC, INTERNAL = DataClassification.PUBLIC, DataClassification.INTERNAL


def provider(endpoint: str = "http://127.0.0.1:47991", **more: Any) -> Any:
    return parse_settings({"provider_id": "painter", "kind": "openai_compatible", "endpoint": endpoint, "enabled": True,
                           "project_ids": ["p"], "image_model": "sd-turbo", "timeout_seconds": 5, **more})


def book(tmp_path: Path) -> ReservationBook:
    return ReservationBook(tmp_path / "reservations.json")


def failed(code: str, server: FakeImageServer, tmp_path: Path, **more: Any) -> None:
    with server, pytest.raises(CallFailed) as found:
        images.make(provider(server.endpoint, **more), Wish("a pump"), book=book(tmp_path))
    assert found.value.code == code


def test_the_request_is_typed_and_the_picture_is_rebuilt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAINTER_KEY", "k-1")
    with FakeImageServer(jpeg()) as server:
        picture, raw = images.make(provider(server.endpoint, auth_env="PAINTER_KEY"), Wish("a pump", "256x256"),
                                   book=book(tmp_path))
    assert server.requests == [{"path": "/v1/images/generations", "key": "Bearer k-1", "body": {
        "model": "sd-turbo", "prompt": "a pump", "size": "256x256", "n": 1, "response_format": "b64_json"}}]
    assert PLACE in raw and PLACE not in picture.data


def test_a_bad_answer_is_refused(tmp_path: Path) -> None:
    failed("IMAGE_ANSWER_INVALID", FakeImageServer(answer={"data": [{"url": "http://127.0.0.1:9/x.png"}]}), tmp_path)
    failed("IMAGE_ANSWER_INVALID", FakeImageServer(answer=[]), tmp_path)
    failed("PICTURE_FORMAT_NOT_SUPPORTED", FakeImageServer(b"<svg/>"), tmp_path)
    failed("PICTURE_TOO_LARGE", FakeImageServer(png() + b"0" * (MAX_BYTES + 200_000)), tmp_path)
    failed("BACKEND_HTTP_500", FakeImageServer(status=500), tmp_path)
    failed("BACKEND_HTTP_302", FakeImageServer(status=302), tmp_path)
    failed("PROVIDER_KEY_NOT_SET", FakeImageServer(), tmp_path, auth_env="PAINTER_KEY_THAT_IS_NOT_SET")


def test_an_answer_nested_without_end_is_refused() -> None:
    with pytest.raises(CallFailed, match="IMAGE_ANSWER_INVALID"):
        images._decoded(b"[" * 200_000)


def test_a_server_that_drips_is_left_at_the_timeout(tmp_path: Path) -> None:
    failed("BACKEND_TIMEOUT", FakeImageServer(drip=0.4), tmp_path, timeout_seconds=1)


def test_a_server_that_is_off_is_said_plainly(tmp_path: Path) -> None:
    with pytest.raises(CallFailed, match=images.NOT_ANSWERING):
        images.make(provider(), Wish("a pump"), book=book(tmp_path))


@pytest.mark.parametrize("wrong", [{"endpoint": "http://server.example:8080"}, {"kind": "ollama"}])
def test_only_a_server_of_this_computer_can_be_named(wrong: dict[str, str]) -> None:
    with pytest.raises(SetupError, match="PROVIDER_IMAGES_ONLY_FROM_A_SERVER_ON_THIS_COMPUTER"):
        provider(**wrong)


def test_why_it_is_not_available_and_what_works_here(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(tmp_path / "providers.json"))
    store, sight = ProvidersSetupStore(settings.providers_setup_path), VisionBook(settings)

    def put(**more: Any) -> None:
        store.update(store.load().revision, lambda setup: upsert(setup, provider(**more)))

    def making() -> dict[str, Any]:
        return dict(features(settings, [], [], [], sight)["MAKE_PICTURES"])

    assert images.usable(settings, "p", PUBLIC) == ([], images.NO_PROVIDER) and making()["code"] == images.NO_PROVIDER
    put(enabled=False)
    assert images.usable(settings, "p", PUBLIC)[1] == images.NOT_ENABLED == making()["code"]
    put()
    assert images.usable(settings, "other", PUBLIC)[1] == images.usable(settings, "p", INTERNAL)[1] == images.NOT_FOR_PROJECT
    assert making() == {"state": "NOT_HERE", "code": images.NOT_ANSWERING, "with": ["painter"]}
    with FakeImageServer() as server:
        put(endpoint=server.endpoint)
        assert making() == {"state": "WORKS", "code": None, "with": ["painter"]}


def test_a_model_that_was_never_measured_has_no_reference_yet(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(tmp_path / "providers.json"))
    row = {"provider_id": "painter", "model": "new", "governance": "NOT_MEASURED"}
    views = [{"provider_id": "painter", "reachability": {"state": "REACHABLE"}}]
    (found,) = with_sight([row], views, [provider()], VisionBook(settings))
    assert found["pictures"]["code"] == "MODEL_SIGHT_UNKNOWN"


def _row(model: str, sees: bool | None, state: str = "AUTHORIZED_AND_MEASURED") -> dict[str, Any]:
    return {"model": model, "governance": state, "pictures": {
        "supported": sees, "code": "MODEL_SIGHT_UNKNOWN" if sees is None else None}}


@pytest.mark.parametrize(("rows", "code"), [
    ([], "NO_MODEL_FOUND"), ([_row("a", False)], "NO_LOCAL_MODEL_SEES_PICTURES"),
    ([_row("a", None)], "MODEL_SIGHT_UNKNOWN"), ([_row("a", True, "DISCOVERED_ONLY")], "SEEING_MODEL_NOT_AUTHORIZED"),
    ([_row("a", True), _row("b", None)], None)])
def test_the_reason_names_the_nearest_next_step(tmp_path: Path, rows: list[dict[str, Any]], code: str | None) -> None:
    settings = Settings(_env_file=None, PADOS_PROVIDERS_SETUP=str(tmp_path / "providers.json"))
    ollama = [{"provider_id": "o", "kind": "ollama", "reachability": {"state": "REACHABLE"}}]
    found = features(settings, rows, ollama, [], VisionBook(settings))
    assert found["CHAT_PICTURES"]["code"] == found["PICTURE_DRAFTS"]["code"] == code
    assert found["OLLAMA_DOWNLOADS"]["state"] == "WORKS"
