# SPDX-License-Identifier: AGPL-3.0-only
"""The optional semantic search component: only pinned bytes, only pinned hosts, nothing half installed. No network."""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from pados.packs.document_intelligence import embedding_component as component_module
from pados.packs.document_intelligence import engine_bundle
from pados.packs.document_intelligence.embedding_component import (
    ENGINES,
    MODEL,
    SBOM,
    EmbeddingComponent,
    Engine,
    Wheel,
    model_files,
)
from pados.packs.document_intelligence.engine_bundle import EngineError, tree_state, unpack
from pados.packs.document_intelligence.model_pin import ModelFile, ModelPin, ModelRole, TextRecipe
from pados.packs.document_intelligence.pinned_download import (
    DownloadError,
    PinnedFile,
    allowed,
    download,
    part_path,
    take_from_folder,
)
from pados.project_knowledge.tools import ToolError

WEIGHTS, VOCABULARY = b"weights " * 5000, b"{}"
Handler = Callable[[httpx.Request], httpx.Response]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _quiet(_name: str, _done: int, _total: int) -> None:
    """No progress output."""


def _item(data: bytes, url: str = "https://huggingface.co/a/model.onnx") -> PinnedFile:
    return PinnedFile("model.onnx", url, len(data), _sha(data))


def _wheel(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    return buffer.getvalue()


class Host:
    """Answers like huggingface.co and the PyPI file host: a redirect, ranges, and a record of every request."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files, self.requests = files, list[httpx.Request]()
        self.cut: int | None = None  # the connection breaks after this many bytes, once
        self.ranges = True

    def _stream(self, body: bytes) -> httpx.SyncByteStream:
        cut, self.cut = self.cut, None

        class Stream(httpx.SyncByteStream):
            def __iter__(self):  # type: ignore[no-untyped-def]
                yield body if cut is None else body[:cut]
                if cut is not None:
                    raise httpx.ReadError("connection lost")

        return Stream()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        name = request.url.path.rpartition("/")[2]
        if request.url.host == "huggingface.co":
            return httpx.Response(302, headers={"location": f"https://cdn.hf.co/files/{name}"})
        body = self.files[name]
        asked = re.fullmatch(r"bytes=(\d+)-", request.headers.get("range", ""))
        if asked and self.ranges:
            start = int(asked[1])
            return httpx.Response(206, stream=self._stream(body[start:]),
                                  headers={"content-range": f"bytes {start}-{len(body) - 1}/{len(body)}"})
        return httpx.Response(200, stream=self._stream(body))


@pytest.fixture
def host() -> Host:
    wheel = _wheel({"numpy/__init__.py": b"NAME = 'n'\n", "tokenizers/__init__.py": b"", "onnxruntime/__init__.py": b"",
                    "onnxruntime-1.dist-info/LICENSE": b"MIT"})
    return Host({"engine.whl": wheel, "model.onnx": WEIGHTS, "tokenizer.json": VOCABULARY})


@pytest.fixture
def component(tmp_path: Path, host: Host, monkeypatch: pytest.MonkeyPatch) -> EmbeddingComponent:
    monkeypatch.setattr(engine_bundle, "installed_elsewhere", lambda: False)
    monkeypatch.setattr(engine_bundle, "runtime_library_missing", lambda: False)
    monkeypatch.setattr(component_module, "this_platform", lambda: "test")
    reference = tmp_path / "reference"
    (tmp_path / "engine.whl").write_bytes(host.files["engine.whl"])
    unpack([tmp_path / "engine.whl"], reference)
    state = tree_state(reference)
    wheel = Wheel("onnxruntime", "1", "MIT", PinnedFile("engine.whl", "https://files.pythonhosted.org/packages/engine.whl",
                                                       len(host.files["engine.whl"]), _sha(host.files["engine.whl"])))
    pin = ModelPin(pin_id="test-model", role=ModelRole.EMBEDDING, engine="onnx", model_name="a/model", source_repo="a/model",
                   revision="a" * 40, license_spdx="MIT", dimension=4, max_batch=2, max_input_chars=100, timeout_seconds=5,
                   threads=1, max_ram_mb=128,
                   files=(ModelFile(path="onnx/model.onnx", sha256=_sha(WEIGHTS), size=len(WEIGHTS)),
                          ModelFile(path="tokenizer.json", sha256=_sha(VOCABULARY), size=len(VOCABULARY))),
                   recipe=TextRecipe(model_file="onnx/model.onnx", tokenizer_file="tokenizer.json", pooling="mean",
                                     max_tokens=16, pad_id=0, pad_token="[PAD]"))
    return EmbeddingComponent(tmp_path / "models", pin=pin, transport=httpx.MockTransport(host),
                              engines={"test": Engine(state.digest, state.size, (wheel,))})


def _refusal(action: Callable[[], object]) -> str:
    with pytest.raises((ToolError, DownloadError, EngineError)) as refused:
        action()
    return str(refused.value)


# -- the real pins ---------------------------------------------------------------------------------------------------
def test_every_pinned_address_is_allowed_exact_and_permissively_licensed() -> None:
    wheels = [wheel for engine in ENGINES.values() for wheel in engine.wheels]
    files = [*(wheel.file for wheel in wheels), *model_files(MODEL)]
    assert set(ENGINES) == {"win32-x64", "linux-x64"} and all(allowed(item.url) for item in files)
    assert all(re.fullmatch(r"[0-9a-f]{64}", item.sha256) and item.size > 0 for item in files)
    assert all(MODEL.revision in item.url for item in model_files(MODEL))
    assert not any(word in wheel.license for wheel in wheels for word in ("GPL", "UNKNOWN", "Proprietary"))
    assert {wheel.project for wheel in wheels} == set(engine_bundle.MODULES)


@pytest.mark.parametrize("url", [
    "http://huggingface.co/x", "https://huggingface.co.evil.example/x", "https://evil.example/x", "https://evilhf.co/x",
    "https://user:@huggingface.co/x", "https://huggingface.co:8443/x", "file:///etc/passwd", "https://[::1/x", ""])
def test_other_addresses_are_refused(url: str, tmp_path: Path, host: Host) -> None:
    assert not allowed(url)
    assert _refusal(lambda: download(_item(WEIGHTS, url), tmp_path, _quiet,
                                     transport=httpx.MockTransport(host))) == "DOWNLOAD_HOST_REFUSED"
    assert host.requests == []


# -- downloads ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("location", ["http://cdn.hf.co/model.onnx", "https://evil.example/model.onnx", "",
                                      "https://evil.example\\.hf.co/model.onnx", "//evil.example/x", "https://a b.hf.co/x"])
def test_a_redirect_cannot_leave_the_pinned_hosts(location: str, tmp_path: Path) -> None:
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": location})

    assert _refusal(lambda: download(_item(WEIGHTS), tmp_path, _quiet,
                                     transport=httpx.MockTransport(answer))) == "DOWNLOAD_HOST_REFUSED"
    assert set(seen) == {"huggingface.co"}


@pytest.mark.parametrize("ranges", [True, False])
def test_an_interrupted_download_goes_on(tmp_path: Path, host: Host, ranges: bool) -> None:
    host.cut, host.ranges, item = 1000, ranges, _item(WEIGHTS)
    transport = httpx.MockTransport(host)
    assert _refusal(lambda: download(item, tmp_path, _quiet, transport=transport)) == "DOWNLOAD_INTERRUPTED"
    assert part_path(tmp_path, item).stat().st_size == 1000
    assert download(item, tmp_path, _quiet, transport=transport).read_bytes() == WEIGHTS
    assert host.requests[-1].headers["range"] == "bytes=1000-"


def test_the_request_says_nothing_about_this_computer(tmp_path: Path, host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HF_TOKEN", "secret-token")
    download(_item(WEIGHTS), tmp_path, _quiet, transport=httpx.MockTransport(host))
    for request in host.requests:
        assert set(request.headers) == {"host", "accept", "accept-encoding", "connection", "user-agent"}
        assert request.headers["user-agent"] == "component-download/1"


@pytest.mark.parametrize(("body", "code"), [
    (b"x" * len(WEIGHTS), "DOWNLOAD_HASH_MISMATCH"), (WEIGHTS + b"x", "DOWNLOAD_SIZE_MISMATCH"),
    (WEIGHTS[:-1], "DOWNLOAD_INTERRUPTED")], ids=["other", "longer", "shorter"])
def test_other_bytes_are_refused(tmp_path: Path, host: Host, body: bytes, code: str) -> None:
    host.files["model.onnx"] = body
    assert _refusal(lambda: download(_item(WEIGHTS), tmp_path, _quiet, transport=httpx.MockTransport(host))) == code


def test_wrong_bytes_of_an_earlier_attempt_do_not_block_the_next_one(tmp_path: Path, host: Host) -> None:
    item, transport = _item(WEIGHTS), httpx.MockTransport(host)
    part_path(tmp_path, item).write_bytes(b"z" * 10)
    assert _refusal(lambda: download(item, tmp_path, _quiet, transport=transport)) == "DOWNLOAD_HASH_MISMATCH"
    assert download(item, tmp_path, _quiet, transport=transport).read_bytes() == WEIGHTS


def test_a_server_error_is_refused(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(503))
    assert _refusal(lambda: download(_item(WEIGHTS), tmp_path, _quiet, transport=transport)) == "DOWNLOAD_REFUSED_BY_SERVER"


def test_files_from_a_folder_pass_the_same_check(tmp_path: Path) -> None:
    source, target = tmp_path / "usb", tmp_path / "parts"
    source.mkdir()
    target.mkdir()
    item = _item(WEIGHTS)
    assert _refusal(lambda: take_from_folder(item, source, target, _quiet)) == "OFFLINE_FILE_MISSING"
    (source / "model.onnx").write_bytes(WEIGHTS[::-1])
    assert _refusal(lambda: take_from_folder(item, source, target, _quiet)) == "DOWNLOAD_HASH_MISMATCH"
    (source / "model.onnx").write_bytes(WEIGHTS)
    assert take_from_folder(item, source, target, _quiet).read_bytes() == WEIGHTS


# -- archives ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["../out.py", "a/../../out.py", "/out.py", "C:/out.py", "a\\..\\out.py", "a//b.py",
                                  "x.data/scripts/run.exe", "caf\u00e9.py"])
def test_an_archive_cannot_write_outside_its_folder(tmp_path: Path, name: str) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("x")
        info.filename = name  # the constructor would replace the backslash on Windows
        archive.writestr(info, b"x")
    (tmp_path / "a.whl").write_bytes(buffer.getvalue())
    target = tmp_path / "in" / "engine"
    assert _refusal(lambda: unpack([tmp_path / "a.whl"], target)) == "ENGINE_ARCHIVE_REFUSED"
    assert sorted(path.name for path in tmp_path.rglob("*") if path.is_file()) == ["a.whl"]


def test_links_duplicates_and_bombs_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    link = zipfile.ZipInfo("numpy/link")
    link.external_attr = 0o120777 << 16
    with zipfile.ZipFile(tmp_path / "link.whl", "w") as archive:
        archive.writestr(link, "/etc")
    (tmp_path / "a.whl").write_bytes(_wheel({"numpy/a.py": b"1"}))
    (tmp_path / "bad.whl").write_bytes(b"not a zip")
    for number, wheels in enumerate((["link.whl"], ["a.whl", "a.whl"], ["bad.whl"])):
        paths = [tmp_path / name for name in wheels]
        assert _refusal(lambda: unpack(paths, tmp_path / str(number))) == "ENGINE_ARCHIVE_REFUSED"  # noqa: B023
    monkeypatch.setattr(engine_bundle, "MAX_UNPACKED", 0)
    assert _refusal(lambda: unpack([tmp_path / "a.whl"], tmp_path / "bomb")) == "ENGINE_ARCHIVE_REFUSED"


# -- installation ----------------------------------------------------------------------------------------------------------
def test_status_never_uses_the_network_and_install_brings_everything(component: EmbeddingComponent, host: Host) -> None:
    before = component.status()
    assert host.requests == [] and not component.root.exists()
    assert (before.engine, before.files, before.reason) == ("ENGINE_NOT_INSTALLED", "MODEL_DIR_MISSING", "ENGINE_NOT_INSTALLED")
    assert before.download_bytes == sum(part.bytes for part in before.parts)
    component.install(source=None, progress=_quiet)
    after = component.status()
    assert (after.reason, after.engine, after.files, after.download_bytes) == (None, "INSTALLED", "INSTALLED", 0)
    asked = len(host.requests)
    component.install(source=None, progress=_quiet)
    assert len(host.requests) == asked  # nothing is fetched twice
    inventory = json.loads((component.root / SBOM).read_text(encoding="utf-8"))
    assert {item["hashes"][0]["content"] for item in inventory["components"]} == {part.sha256 for part in after.parts}
    assert all(item["licenses"] for item in inventory["components"])
    left = {path.name for path in component.root.iterdir()}
    assert left == {component.engine_folder.name, "test-model", SBOM, "embedding.lock"}


def test_an_interrupted_installation_is_not_used_and_goes_on(component: EmbeddingComponent, host: Host) -> None:
    engine = len(host.files["engine.whl"])
    host.files["engine.whl"], good = b"?" * engine, host.files["engine.whl"]
    assert _refusal(lambda: component.install(source=None, progress=_quiet)) == "DOWNLOAD_HASH_MISMATCH"
    assert component.status().reason == "ENGINE_NOT_INSTALLED"
    host.files["engine.whl"], host.cut = good, 100
    assert _refusal(lambda: component.install(source=None, progress=_quiet)) == "DOWNLOAD_INTERRUPTED"
    assert component.status().unfinished_bytes == 100
    component.install(source=None, progress=_quiet)
    assert component.status().reason is None


def test_a_complete_file_is_not_fetched_again_after_the_next_one_failed(component: EmbeddingComponent, host: Host) -> None:
    host.files["tokenizer.json"] = b"[]"
    assert _refusal(lambda: component.install(source=None, progress=_quiet)) == "DOWNLOAD_HASH_MISMATCH"
    host.files["tokenizer.json"] = VOCABULARY
    host.requests.clear()
    component.install(source=None, progress=_quiet)
    assert {request.url.path.rpartition("/")[2] for request in host.requests} == {"tokenizer.json"}


def test_an_offline_folder_needs_no_network(component: EmbeddingComponent, host: Host, tmp_path: Path) -> None:
    source = tmp_path / "usb"
    source.mkdir()
    for name, data in host.files.items():
        (source / name).write_bytes(data)
    component.install(source=source, progress=_quiet)
    assert component.status().reason is None and host.requests == []


def test_changed_files_close_the_component_and_are_replaced(component: EmbeddingComponent) -> None:
    component.install(source=None, progress=_quiet)
    added = component.engine_folder / "numpy" / "added.py"
    added.write_text("", encoding="utf-8")
    fresh = EmbeddingComponent(component.root, pin=component.pin, engines={"test": component._engine},  # type: ignore[dict-item]
                               transport=component._transport)
    assert fresh.status().engine == "ENGINE_FILES_CHANGED"
    (component.model_folder / "tokenizer.json").write_bytes(b"[]")
    assert fresh.status().files == "MODEL_FILE_DIGEST_MISMATCH"
    fresh.install(source=None, progress=_quiet)
    assert fresh.status().reason is None and not added.exists()


def test_removal_leaves_other_files_alone(component: EmbeddingComponent) -> None:
    component.install(source=None, progress=_quiet)
    other = component.root / "another-model" / "model.onnx"
    other.parent.mkdir()
    other.write_bytes(b"mine")
    (component.root / ".new-stopped").mkdir()  # a process that was killed while it installed
    component.remove()
    assert not (component.root / ".new-stopped").exists()
    assert component.status().reason == "ENGINE_NOT_INSTALLED" and other.read_bytes() == b"mine"
    assert not component.engine_folder.exists() and not component.model_folder.exists()
    component.remove()  # nothing to do is no error


def test_a_component_in_use_stays_whole(component: EmbeddingComponent, monkeypatch: pytest.MonkeyPatch) -> None:
    component.install(source=None, progress=_quiet)

    def refuse(*_args: object) -> None:
        raise PermissionError

    monkeypatch.setattr(component_module.os, "replace", refuse)
    assert _refusal(component.remove) == "COMPONENT_IN_USE"
    assert component.status().reason is None
    assert not list(component.root.glob(".removed-*"))


def test_a_full_disk_and_a_second_installation_are_refused(component: EmbeddingComponent, host: Host,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.connectivity.storage import store_lock

    component.root.mkdir()
    with store_lock(component.root / "embedding"):
        assert _refusal(lambda: component.install(source=None, progress=_quiet)) == "COMPONENT_BUSY"
    usage = shutil.disk_usage(component.root)
    monkeypatch.setattr(component_module.shutil, "disk_usage", lambda _path: usage._replace(free=1024))
    assert _refusal(lambda: component.install(source=None, progress=_quiet)) == "COMPONENT_DISK_FULL"
    assert host.requests == []


def test_another_platform_is_refused_before_any_download(component: EmbeddingComponent, host: Host) -> None:
    other = EmbeddingComponent(component.root, pin=component.pin, engines={}, transport=httpx.MockTransport(host))
    assert _refusal(lambda: other.install(source=None, progress=_quiet)) == "ENGINE_PLATFORM_UNSUPPORTED"
    assert host.requests == []


# -- activation --------------------------------------------------------------------------------------------------------------
def test_the_engine_is_verified_again_before_its_code_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(engine_bundle, "MODULES", ("pados_test_engine",))
    monkeypatch.setattr(engine_bundle, "_ACTIVE", set())
    root = tmp_path / "engine"
    package = root / "pados_test_engine"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    good = tree_state(root).digest
    marker = tmp_path / "ran"
    (package / "__init__.py").write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
    assert _refusal(lambda: engine_bundle.activate(root, good)) == "ENGINE_FILES_CHANGED"
    assert not marker.exists() and str(root) not in sys.path
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "stale.pyc").write_bytes(b"x")
    engine_bundle.activate(root, good)
    assert engine_bundle.active(root) and sys.path[-1] == str(root)
    assert not (package / "__pycache__").exists() and tree_state(root).digest == good
    monkeypatch.delitem(sys.modules, "pados_test_engine")


def test_an_engine_that_cannot_be_imported_is_a_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(engine_bundle, "MODULES", ("pados_broken_engine",))
    (tmp_path / "pados_broken_engine.py").write_text("raise OSError('a path')\n", encoding="utf-8")
    assert _refusal(lambda: engine_bundle.activate(tmp_path, tree_state(tmp_path).digest)) == "ENGINE_LOAD_FAILED"
    assert str(tmp_path) not in sys.path and not engine_bundle.active(tmp_path)


def test_the_cpp_runtime_beside_the_packaged_python_is_enough(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A clean Windows has no msvcp140.dll; the packaged PADOS brings it. ONNX Runtime needs all three."""
    monkeypatch.setattr(engine_bundle.sys, "platform", "win32")
    monkeypatch.setattr(engine_bundle.sys, "base_prefix", str(tmp_path))
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path / "clean-windows"))
    for name in ("vcruntime140_1.dll", "msvcp140.dll"):
        assert engine_bundle.runtime_library_missing()
        (tmp_path / name).touch()
    assert engine_bundle.runtime_library_missing()
    (tmp_path / "msvcp140_1.dll").touch()
    assert not engine_bundle.runtime_library_missing()
