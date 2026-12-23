# SPDX-License-Identifier: AGPL-3.0-only
"""Model downloads against SIMULATED publishers and a SIMULATED Ollama over real HTTP."""
from __future__ import annotations

import json
import shutil
import socket
import threading
import time
from collections import namedtuple
from collections.abc import Iterator
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.config import Settings
from pados.model_downloads import service as service_module
from pados.model_downloads import transfer
from pados.model_downloads.https import DownloadRefused, connect_public
from pados.model_downloads.offers import gguf_offer, ollama_offer
from pados.model_downloads.routes import register_download_routes
from pados.model_downloads.service import ModelDownloads, Wanted
from tests.model_downloads.fake_publisher import Publisher, ollama, publisher, sha

GGUF = b"GGUF" + bytes(range(256)) * 12_000
LICENCE = b"\n  Apache License\nVersion 2.0\n\x1b[31mtext"
COMMIT = "c" * 40
PLAIN = "https://files.example/small.gguf"
PRIVATE = str(ip_address(0x0A000004))  # an address of a home or company network


@pytest.fixture
def pub() -> Iterator[Publisher]:
    with publisher() as made:
        yield made


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(service_module, "BEAT_SECONDS", 0.0)
    monkeypatch.setattr(transfer, "BLOCK", 100_000)
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "ollama"))
    (tmp_path / "ollama" / "blobs").mkdir(parents=True)


def desk(pub: Publisher, tmp_path: Path, base: str = "http://127.0.0.1:9") -> ModelDownloads:
    return ModelDownloads(Settings(PADOS_PROVIDERS_SETUP=str(tmp_path / "own" / "providers.json"), OLLAMA_BASE_URL=base),
                          connect=pub.connect)


def code(act: Any) -> str:
    with pytest.raises(DownloadRefused) as found:
        act()
    return found.value.code


def registry(pub: Publisher, *, layers: list[tuple[str, bytes]] | None = None) -> dict[str, Any]:
    parts = layers if layers is not None else [("model", b"m" * 1000), ("projector", b"p" * 500), ("license", LICENCE)]
    manifest = {"schemaVersion": 2, "config": {"mediaType": "x", "digest": f"sha256:{sha(b'{}')}", "size": 2},
                "layers": [{"mediaType": f"application/vnd.ollama.image.{kind}", "digest": f"sha256:{sha(data)}",
                            "size": len(data)} for kind, data in parts]}
    pub.pages["/v2/library/tiny/manifests/2b"] = (200, {}, json.dumps(manifest).encode())
    for _, data in parts:
        pub.pages[f"/v2/library/tiny/blobs/sha256:{sha(data)}"] = (200, {}, data)
    return manifest


def hugging_face(pub: Publisher, *, stated: str = "", licence: str | None = "apache-2.0") -> str:
    pub.pages["/api/models/org/repo/revision/main"] = (200, {}, json.dumps(
        {"sha": COMMIT, "cardData": {"license": licence}}).encode())
    pub.pages[f"/api/models/org/repo/paths-info/{COMMIT}"] = (200, {}, json.dumps(
        [{"path": "sub/m.gguf", "lfs": {"oid": stated or sha(GGUF), "size": len(GGUF)}}]).encode())
    pub.pages[f"/org/repo/resolve/{COMMIT}/sub/m.gguf"] = (302, {"Location": "https://cdn.example/x?sig=1"}, b"")
    pub.files["/x?sig=1"] = GGUF
    return "https://huggingface.co/org/repo/resolve/main/sub/m.gguf"


# --- what is shown first ----------------------------------------------------------------------------------------------
def test_an_ollama_model_is_shown_with_its_size_licence_and_projector(pub: Publisher, tmp_path: Path) -> None:
    registry(pub)
    found = desk(pub, tmp_path).offer(Wanted(model="tiny:2b"))
    assert (found["name"], found["size_bytes"], found["licence"]) == ("tiny:2b", 1502 + len(LICENCE), "Apache License")
    assert found["has_projector"] is True and "\x1b" not in found["licence_text"]
    assert found["digest"] == sha(pub.pages["/v2/library/tiny/manifests/2b"][2]) and found["disk"]["enough"] is True


@pytest.mark.parametrize(("name", "expected"), [
    ("../x", "MODEL_NAME_INVALID"), ("hf.co/a/b:c", "MODEL_NAME_INVALID"), ("a b", "MODEL_NAME_INVALID"),
    ("tiny:none", "MODEL_NOT_FOUND_AT_PUBLISHER")])
def test_a_wrong_name_is_refused(pub: Publisher, name: str, expected: str) -> None:
    assert code(lambda: ollama_offer(name, connect=pub.connect)) == expected


def test_a_model_that_runs_at_the_publisher_and_a_changed_licence_are_refused(pub: Publisher) -> None:
    registry(pub, layers=[("license", LICENCE)])
    assert code(lambda: ollama_offer("tiny:2b", connect=pub.connect)) == "MODEL_HAS_NO_FILES"
    registry(pub)
    pub.pages[f"/v2/library/tiny/blobs/sha256:{sha(LICENCE)}"] = (200, {}, b"other")
    assert code(lambda: ollama_offer("tiny:2b", connect=pub.connect)) == "PUBLISHER_ANSWER_INVALID"


def test_a_hugging_face_file_is_pinned_to_its_commit_with_the_stated_digest(pub: Publisher) -> None:
    url = hugging_face(pub)
    found = gguf_offer(url, None, connect=pub.connect)
    assert found.source == f"https://huggingface.co/org/repo/resolve/{COMMIT}/sub/m.gguf"
    assert (found.digest, found.digest_basis, found.licence) == (sha(GGUF), "STATED_BY_THE_PUBLISHER", "apache-2.0")
    assert code(lambda: gguf_offer(url, "0" * 64, connect=pub.connect)) == "MODEL_FILE_DIGEST_DIFFERS"
    hugging_face(pub, licence=None)
    assert gguf_offer(url, None, connect=pub.connect).licence is None


@pytest.mark.parametrize(("url", "digest", "expected"), [
    ("http://files.example/a.gguf", "0" * 64, "DOWNLOAD_URL_INVALID"),
    ("https://u:p@example.org/a.gguf", "0" * 64, "DOWNLOAD_URL_INVALID"),
    ("https://files.example:8443/a.gguf", "0" * 64, "DOWNLOAD_URL_INVALID"),
    ("https://files.example/a.gguf?key=1", "0" * 64, "DOWNLOAD_URL_INVALID"),
    ("https://files.example/a.exe", "0" * 64, "MODEL_FILE_NAME_INVALID"),
    ("https://files.example/..%5Cx.gguf", "0" * 64, "MODEL_FILE_NAME_INVALID"),
    ("https://files.example/con.gguf", "0" * 64, "MODEL_FILE_NAME_INVALID"),
    (PLAIN, None, "SHA256_NEEDED"), (PLAIN, "xyz", "SHA256_INVALID")])
def test_a_wrong_address_or_digest_is_refused(pub: Publisher, url: str, digest: str | None, expected: str) -> None:
    pub.files["/small.gguf"] = GGUF
    assert code(lambda: gguf_offer(url, digest, connect=pub.connect)) == expected


@pytest.mark.parametrize("address", ["127.0.0.1", PRIVATE, "169.254.169.254", "::1", f"::ffff:{PRIVATE}", "100.64.0.1",
                                     "64:ff9b::7f00:1", "64:ff9b::a00:1", "::127.0.0.1", "fec0::1", "192.88.99.1", "2002:7f00:1::1"])
def test_an_address_inside_the_network_is_not_contacted(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", (address, 443))])
    assert code(lambda: connect_public("files.example")) == "DOWNLOAD_ADDRESS_NOT_PUBLIC"


def test_a_redirect_is_checked_like_the_first_address(pub: Publisher) -> None:
    pub.pages["/small.gguf"] = (302, {"Location": "http://127.0.0.1/x"}, b"")
    assert code(lambda: gguf_offer(PLAIN, sha(GGUF), connect=pub.connect)) == "DOWNLOAD_URL_INVALID"
    pub.pages["/small.gguf"] = (302, {"Location": "https://[bad"}, b"")
    assert code(lambda: gguf_offer(PLAIN, sha(GGUF), connect=pub.connect)) == "DOWNLOAD_URL_INVALID"
    pub.pages["/small.gguf"] = (302, {"Location": PLAIN}, b"")
    assert code(lambda: gguf_offer(PLAIN, sha(GGUF), connect=pub.connect)) == "DOWNLOAD_TOO_MANY_REDIRECTS"


def test_an_answer_nested_without_end_is_refused(pub: Publisher) -> None:
    pub.pages["/v2/library/tiny/manifests/2b"] = (200, {}, b"[" * 200_000)
    assert code(lambda: ollama_offer("tiny:2b", connect=pub.connect)) == "PUBLISHER_ANSWER_INVALID"
    assert code(lambda: transfer._pull_line("[" * 60_000)) == "OLLAMA_ANSWER_INVALID"


# --- a GGUF file ------------------------------------------------------------------------------------------------------
def pulled(made: ModelDownloads, wanted: Wanted) -> dict[str, Any]:
    return made.run(wanted, made.offer(wanted)["offer_id"], by="test")


def test_a_file_arrives_is_compared_and_named(pub: Publisher, tmp_path: Path) -> None:
    made = desk(pub, tmp_path)
    found = pulled(made, Wanted(url=hugging_face(pub)))
    assert (found["state"], found["compared"], found["done_bytes"]) == ("DONE", "VERIFIED", len(GGUF))
    assert Path(found["file"]).read_bytes() == GGUF and list(made.files.glob("*.part")) == []
    assert made.list()[0]["id"] == found["id"] and "authorization" not in {key.lower() for _, _, h in pub.seen for key in h}
    assert pulled(made, Wanted(url=hugging_face(pub)))["state"] == "DONE"  # it is there already


@pytest.mark.parametrize("ranges", [True, False])
def test_an_interrupted_file_is_continued(pub: Publisher, tmp_path: Path, ranges: bool) -> None:
    pub.files["/small.gguf"], pub.cut = GGUF, 700_000
    made, wanted = desk(pub, tmp_path), Wanted(url=PLAIN, sha256=sha(GGUF))
    offer = made.offer(wanted)
    assert (first := made.run(wanted, offer["offer_id"], by="test"))["code"] == "DOWNLOAD_INTERRUPTED" and first["state"] == "FAILED"
    (part,) = made.files.glob("*.part")
    assert 0 < (have := part.stat().st_size) <= 700_000
    assert made.offer(wanted)["disk"]["needed_bytes"] == len(GGUF) - have
    pub.ranges = ranges
    if not ranges:
        pub.pages["/small.gguf"] = (200, {}, GGUF)
    assert made.run(wanted, offer["offer_id"], by="test")["state"] == "DONE"
    assert pub.seen[-1][2]["range"] == f"bytes={have}-" and (made.files / "small.gguf").read_bytes() == GGUF


def test_a_full_disk_is_not_called_an_unreachable_server(pub: Publisher, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    pub.files["/small.gguf"] = GGUF
    made, wanted, real = desk(pub, tmp_path), Wanted(url=PLAIN, sha256=sha(GGUF)), Path.open

    def full(path: Path, mode: str = "r", *more: Any, **named: Any) -> Any:
        opened = real(path, mode, *more, **named)
        if path.suffix != ".part" or "r" in mode:
            return opened
        opened.close()
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "open", full)
    assert pulled(made, wanted)["code"] == "DOWNLOAD_COULD_NOT_BE_STORED"
    monkeypatch.setattr(Path, "open", real)
    pub.cut = 1000
    assert pulled(made, wanted)["code"] == "DOWNLOAD_INTERRUPTED"


def test_a_changed_piece_a_wrong_digest_and_another_file_do_not_pass(pub: Publisher, tmp_path: Path) -> None:
    pub.files["/small.gguf"], pub.cut = GGUF, 700_000
    made, wanted = desk(pub, tmp_path), Wanted(url=PLAIN, sha256=sha(GGUF))
    pulled(made, wanted)
    (part,) = made.files.glob("*.part")
    part.write_bytes(b"GGUFx" + part.read_bytes()[5:])
    assert pulled(made, wanted)["code"] == "MODEL_FILE_DIGEST_DIFFERS" and list(made.files.iterdir()) == []
    pub.files["/small.gguf"] = b"<html>" + GGUF[6:]
    assert pulled(made, wanted)["code"] == "MODEL_FILE_IS_NOT_GGUF"
    (made.files / "small.gguf").write_bytes(b"mine")
    assert pulled(made, wanted)["code"] == "MODEL_FILE_NAME_TAKEN" and (made.files / "small.gguf").read_bytes() == b"mine"


def test_only_what_was_shown_is_downloaded_and_only_with_room(pub: Publisher, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    made, wanted = desk(pub, tmp_path), Wanted(url=hugging_face(pub))
    offer = made.offer(wanted)
    hugging_face(pub, stated="d" * 64)
    assert code(lambda: made.run(wanted, offer["offer_id"], by="test")) == "DOWNLOAD_OFFER_CHANGED"
    hugging_face(pub)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage(1, 1, 2 * 1024**3))
    assert made.offer(wanted)["disk"]["enough"] is False
    assert code(lambda: made.start(wanted, offer["offer_id"], by="test")) == "NOT_ENOUGH_DISK_SPACE"
    assert made.list() == [] and not made.files.exists()


# --- Ollama -----------------------------------------------------------------------------------------------------------
def _lines(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    layer = manifest["layers"][0]
    return [{"status": "pulling manifest"},
            *({"status": "pulling", "digest": layer["digest"], "total": 1000, "completed": n} for n in (100, 1000)),
            {"status": "success"}]


def test_ollama_pulls_and_the_result_is_compared(pub: Publisher, tmp_path: Path) -> None:
    lines = _lines(registry(pub))
    digest = sha(pub.pages["/v2/library/tiny/manifests/2b"][2])
    with ollama(lines, [{"name": "tiny:2b", "digest": digest}]) as (base, asked):
        found = pulled(desk(pub, tmp_path, base), Wanted(model="tiny:2b"))
    assert (found["state"], found["compared"], found["file"]) == ("DONE", "VERIFIED", None)
    assert asked == [{"model": "tiny:2b", "stream": True}]


def test_another_model_at_ollama_is_said(pub: Publisher, tmp_path: Path) -> None:
    lines = _lines(manifest := registry(pub))
    with ollama(lines, [{"name": "tiny:2b", "digest": "0" * 64}]) as (base, _):
        made = desk(pub, tmp_path, base)
        assert pulled(made, Wanted(model="tiny:2b"))["compared"] == "NOT_COMPARED"
        stored = tmp_path / "ollama" / "manifests" / "registry.ollama.ai" / "library" / "tiny" / "2b"
        stored.parent.mkdir(parents=True)
        stored.write_text(json.dumps(manifest), encoding="utf-8")
        assert pulled(made, Wanted(model="tiny:2b"))["compared"] == "VERIFIED"
        stored.write_text(json.dumps({**manifest, "layers": manifest["layers"][:1]}), encoding="utf-8")
        assert pulled(made, Wanted(model="tiny:2b"))["code"] == "MODEL_CHANGED_AT_PUBLISHER"
    with ollama([{"error": "disk /home/x is full"}], []) as (base, _):
        assert pulled(desk(pub, tmp_path, base), Wanted(model="tiny:2b"))["code"] == "OLLAMA_COULD_NOT_DOWNLOAD"
    assert pulled(desk(pub, tmp_path), Wanted(model="tiny:2b"))["code"] == "OLLAMA_NOT_REACHABLE"
    far = desk(pub, tmp_path, "http://192.0.2.1:11434")
    assert code(lambda: far.offer(Wanted(model="tiny:2b"))) == "OLLAMA_IS_ON_ANOTHER_COMPUTER"


def _app(made: ModelDownloads) -> TestClient:
    app = FastAPI()
    register_download_routes(app, made.settings, control_auth=Depends(lambda: None), downloads=made)
    return TestClient(app)


def _until(client: TestClient, state: str) -> dict[str, Any]:
    for _ in range(200):
        (found,) = client.get("/control/model-downloads").json()["downloads"]
        if found["state"] == state:
            return dict(found)
        time.sleep(0.02)
    raise AssertionError(found)


def test_the_page_starts_watches_and_cancels_one_download(pub: Publisher, tmp_path: Path) -> None:
    lines, go = _lines(registry(pub)), threading.Event()
    with ollama(lines, [], before_line=lambda number: number < 2 or go.wait(60) and None) as (base, _):
        client = _app(desk(pub, tmp_path, base))
        offer = client.post("/control/model-downloads/offer", json={"model": "tiny:2b"}).json()["offer"]
        body = {"model": "tiny:2b", "offer_id": offer["offer_id"]}
        started = client.post("/control/model-downloads", json=body)
        assert started.status_code == 200 and started.json()["download"]["state"] == "RUNNING"
        assert client.post("/control/model-downloads", json=body).json()["detail"] == "DOWNLOAD_ALREADY_RUNNING"
        route = f"/control/model-downloads/{started.json()['download']['id']}/cancel"
        assert client.post(route).status_code == 200
        go.set()
        _until(client, "CANCELLED")
        assert client.post(route).json()["detail"] == "DOWNLOAD_NOT_RUNNING"
    assert client.post("/control/model-downloads/..%2Fx/cancel").status_code == 404
    assert client.post("/control/model-downloads/offer", json={}).json()["detail"] == "MODEL_NAME_OR_URL_NEEDED"


def test_a_record_that_is_being_replaced_is_read_again(pub: Publisher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = desk(pub, tmp_path)
    found, real, failures = pulled(made, Wanted(url=hugging_face(pub))), service_module.read_json, [None, None]
    monkeypatch.setattr(service_module, "read_json", lambda path: failures.pop() if failures else real(path))
    assert made.read(found["id"])["state"] == "DONE" and failures == []


def test_a_download_whose_program_ended_is_not_shown_as_running(pub: Publisher, tmp_path: Path) -> None:
    made = desk(pub, tmp_path)
    found = pulled(made, Wanted(url=hugging_face(pub)))
    path = made.records / f"{found['id']}.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "state": "RUNNING"}), encoding="utf-8")
    assert made.list()[0]["state"] == "INTERRUPTED"
    with service_module.store_lock(made.records / service_module.PLACE), \
            service_module.store_lock(made._own_place("b" * 16)):  # another download runs now
        assert made.read(found["id"])["state"] == "INTERRUPTED"
        assert code(lambda: made.cancel(found["id"])) == "DOWNLOAD_NOT_RUNNING"
    with service_module.store_lock(made._own_place(found["id"])):
        assert made.read(found["id"])["state"] == "RUNNING"
