# SPDX-License-Identifier: AGPL-3.0-only
"""The direct ONNX text engine and its place behind the knowledge port, with stand-ins for the native libraries."""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from pados.packs.document_intelligence import onnx_engine
from pados.packs.document_intelligence.embedding_component import MODEL, EmbeddingComponent
from pados.packs.document_intelligence.local_models import EngineIdentity, LocalModelError, PinnedTextEmbedder
from pados.packs.document_intelligence.model_pin import BUILTIN_PINS, ModelFile, ModelPin, ModelRole, TextRecipe
from pados.packs.knowledge.provider import PinnedEmbedder, PinnedModels
from pados.project_knowledge.tools import ToolError

np = pytest.importorskip("numpy")
FILES = {"model.onnx": b"graph", "tokenizer.json": b"{}"}


def _pin(**changes: Any) -> ModelPin:
    fields: dict[str, Any] = {
        "pin_id": "test-model", "role": ModelRole.EMBEDDING, "engine": "onnx", "model_name": "a/model", "source_repo": "a/model",
        "revision": "a" * 40, "license_spdx": "MIT", "dimension": 2, "max_batch": 2, "max_input_chars": 100,
        "timeout_seconds": 5, "threads": 1, "max_ram_mb": 128,
        "files": tuple(ModelFile(path=name, sha256=hashlib.sha256(data).hexdigest(), size=len(data))
                       for name, data in FILES.items()),
        "recipe": TextRecipe(model_file="model.onnx", tokenizer_file="tokenizer.json", pooling="mean", max_tokens=16,
                             query_prefix="query: ", passage_prefix="passage: ", pad_id=0, pad_token="[PAD]")}
    return ModelPin(**{**fields, **changes})


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for name, data in FILES.items():
        (tmp_path / name).write_bytes(data)
    return tmp_path


class Tokenizer:
    """One token per character, four per window, at most as many windows as the text needs."""

    seen: list[str] = []

    def enable_truncation(self, *, max_length: int, stride: int) -> None:
        assert stride < max_length

    def enable_padding(self, *, pad_id: int, pad_token: str) -> None: ...

    def encode_batch(self, documents: list[str]) -> list[Any]:
        Tokenizer.seen += documents
        found = []
        for text in documents:
            windows = [SimpleNamespace(ids=[ord(c) for c in text[i:i + 4].ljust(4, "\0")], overflowing=[],
                                       attention_mask=[int(i + n < len(text)) for n in range(4)]) for i in range(0, len(text), 4)]
            windows[0].overflowing = windows[1:]
            found.append(windows[0])
        return found


class Session:
    """The token embedding is (1, 0) for "a" and (0, 1) for anything else; padding would add (9, 9)."""

    batches: list[int] = []

    def __init__(self, data: bytes, **options: Any) -> None:
        assert data == FILES["model.onnx"] and options["providers"] == ["CPUExecutionProvider"]

    def get_inputs(self) -> list[Any]:
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def run(self, _names: None, inputs: dict[str, Any]) -> list[Any]:
        ids = inputs["input_ids"]
        Session.batches.append(len(ids))
        return [np.array([[(9, 9) if t == 0 else (1, 0) if t == ord("a") else (0, 1) for t in row] for row in ids], dtype="float32")]


@pytest.fixture
def native(monkeypatch: pytest.MonkeyPatch) -> None:
    options = type("Options", (), {"add_session_config_entry": lambda self, _name, _value: None})
    modules = {"numpy": np, "tokenizers": SimpleNamespace(Tokenizer=SimpleNamespace(from_buffer=lambda _data: Tokenizer())),
               "onnxruntime": SimpleNamespace(SessionOptions=options, InferenceSession=lambda data, sess_options, providers:
                                              Session(data, providers=providers))}
    monkeypatch.setattr(onnx_engine, "importlib", SimpleNamespace(import_module=modules.__getitem__))
    monkeypatch.setattr(Tokenizer, "seen", [])
    monkeypatch.setattr(Session, "batches", [])


@pytest.mark.usefixtures("native")
def test_padding_does_not_count_and_every_window_does(folder: Path) -> None:
    backend = onnx_engine.onnx_embedding(_pin(), folder)
    assert backend.embed(["ab", "aaaab"], 2) == [pytest.approx([0.7071, 0.7071], abs=1e-3), pytest.approx([1.0, 1.0])]
    assert Session.batches == [2, 1]  # three windows, never more than the batch size at once
    Session.batches.clear()
    backend.embed(["a" * 100], 2)
    assert sum(Session.batches) == onnx_engine.MAX_WINDOWS


@pytest.mark.usefixtures("native")
def test_the_first_token_can_be_the_vector(folder: Path) -> None:
    recipe = _pin().recipe
    assert recipe is not None
    backend = onnx_engine.onnx_embedding(_pin(recipe=recipe.model_copy(update={"pooling": "cls"})), folder)
    assert backend.embed(["abbb"], 1) == [[1.0, 0.0]]


@pytest.mark.usefixtures("native")
@pytest.mark.parametrize(("data", "code"), [(b"grapH", "MODEL_FILE_DIGEST_MISMATCH"), (b"graph!", "MODEL_FILE_SIZE_MISMATCH"),
                                            (None, "MODEL_FILE_MISSING")])
def test_the_bytes_that_are_loaded_are_the_checked_ones(folder: Path, data: bytes | None, code: str) -> None:
    (folder / "model.onnx").unlink()
    if data is not None:
        (folder / "model.onnx").write_bytes(data)
    with pytest.raises(LocalModelError, match=code):
        onnx_engine.onnx_embedding(_pin(), folder)


@pytest.mark.usefixtures("native")
def test_too_little_memory_is_a_refusal(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import psutil

    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=127 * onnx_engine.MIB))
    with pytest.raises(LocalModelError, match="LOCAL_MODEL_MEMORY_LOW"):
        onnx_engine.onnx_embedding(_pin(), folder)


def test_a_recipe_belongs_to_the_onnx_engine_and_names_pinned_files() -> None:
    recipe = _pin().recipe
    assert recipe is not None
    for changes in ({"recipe": None}, {"engine": "fastembed"},
                    {"recipe": recipe.model_copy(update={"model_file": "other.onnx"})}):
        with pytest.raises(ValueError, match="MODEL_PIN_RECIPE_INVALID"):
            _pin(**changes)
    changed = recipe.model_copy(update={"query_prefix": ""})
    assert _pin().digest != _pin(recipe=changed).digest


def test_the_digests_in_stored_evidence_stay_what_they_were() -> None:
    assert {name: pin.digest[:16] for name, pin in BUILTIN_PINS.items()} == {
        "bge-small-en-v1.5-onnx-q": "704dcf03c8c25520", "ms-marco-minilm-l6-v2-onnx": "6c0a15fda2d40dfb"}


# -- behind the port -----------------------------------------------------------------------------------------------------
@pytest.mark.usefixtures("native")
def test_questions_and_passages_get_their_own_prefix(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    identity = EngineIdentity("t", "1", "r", "1", ("CPUExecutionProvider",), "cpu", 1)
    component = EmbeddingComponent(tmp_path)
    monkeypatch.setattr(component, "engine_unavailable", lambda: None)
    embedder = PinnedEmbedder(PinnedTextEmbedder(_pin(), folder, factory=onnx_engine.onnx_embedding, identity=identity), component)
    assert embedder.unavailable() is None
    embedder.embed(["one", "two"])
    embedder.embed_query("three")
    assert Tokenizer.seen == ["passage: one", "passage: two", "query: three"]
    monkeypatch.setattr(component, "engine_unavailable", lambda: "ENGINE_NOT_INSTALLED")
    assert embedder.unavailable() == "ENGINE_NOT_INSTALLED"
    with pytest.raises(ToolError, match="ENGINE_NOT_INSTALLED"):
        embedder.embed_query("four")


def test_a_question_goes_before_the_rest_of_an_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    first, asked = threading.Event(), threading.Event()

    class Engine:
        pin, lock = _pin(max_batch=1), threading.Lock()

        def embed(self, texts: list[str]) -> Any:
            if texts[0].startswith("query"):
                asked.set()
            with self.lock:
                order.append(texts[0])
                if texts == ["passage: 1"]:
                    first.set()
                    assert asked.wait(10)
            return SimpleNamespace(vectors=((1.0,),))

    component = EmbeddingComponent(tmp_path)
    monkeypatch.setattr(component, "engine_unavailable", lambda: None)
    embedder = PinnedEmbedder(cast(PinnedTextEmbedder, Engine()), component)
    indexing = threading.Thread(target=embedder.embed, args=(["1", "2", "3"],))
    indexing.start()
    assert first.wait(10)
    embedder.embed_query("now")
    indexing.join(10)
    assert order == ["passage: 1", "query: now", "passage: 2", "passage: 3"]


def test_one_engine_serves_the_whole_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_MODEL_ROOT", str(tmp_path / "models"))
    models = PinnedModels()
    first = models.embedder(MODEL.pin_id)
    assert models.embedder(MODEL.pin_id) is first and models.component() is models.component()
    assert first.unavailable() in {"MODEL_DIR_MISSING", "ENGINE_NOT_INSTALLED"}
    with pytest.raises(ToolError, match="MODEL_PIN_UNKNOWN"):
        models.embedder("another-model")
    assert not (tmp_path / "models").exists()
