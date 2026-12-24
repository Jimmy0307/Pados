# SPDX-License-Identifier: AGPL-3.0-only
"""The model of the search by meaning runs in a worker of its own (DI-1): real processes with the test engine."""
from __future__ import annotations

import ast
import hashlib
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from pados.packs.document_intelligence.embedding_component import EmbeddingComponent
from pados.packs.document_intelligence.local_models import EngineIdentity, PinnedTextEmbedder
from pados.packs.document_intelligence.model_pin import ModelFile, ModelPin, ModelRole
from pados.packs.document_intelligence.model_worker import SubprocessModelBackend, subprocess_factory
from pados.packs.knowledge import provider
from pados.packs.knowledge.provider import PinnedEmbedder
from pados.packs.knowledge.refused_texts import FILE, RefusedTexts
from pados.packs.knowledge.worker_care import CareLimits
from pados.project_knowledge.indexing import vectors_of
from pados.project_knowledge.tools import TEXT_REFUSED, ToolError

SRC = Path(__file__).resolve().parents[3] / "src" / "pados"
IDENTITY = EngineIdentity("hashing", "1", "worker", "1", ("CPUExecutionProvider",), "cpu", 1)
Make = Callable[..., PinnedEmbedder]


def _pin(folder: Path, **changes: Any) -> ModelPin:
    (folder / "model.onnx").write_bytes(b"weights")
    fields: dict[str, Any] = {
        "pin_id": "care-test", "role": ModelRole.EMBEDDING, "engine": "fastembed", "model_name": "t/m", "source_repo": "t/m",
        "revision": "d" * 40, "license_spdx": "MIT", "dimension": 8, "max_batch": 4, "max_input_chars": 512,
        "timeout_seconds": 20.0, "threads": 1, "max_ram_mb": 256,
        "files": (ModelFile(path="model.onnx", sha256=hashlib.sha256(b"weights").hexdigest(), size=7),)}
    return ModelPin(**{**fields, **changes})


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Make]:
    made: list[PinnedTextEmbedder] = []
    folder = tmp_path / "model"
    folder.mkdir()

    def build(limits: CareLimits | None = None, **pin: Any) -> PinnedEmbedder:
        (tmp_path / "root").mkdir(exist_ok=True)
        component = EmbeddingComponent(tmp_path / "root")
        monkeypatch.setattr(component, "engine_unavailable", lambda: None)
        engine = PinnedTextEmbedder(_pin(folder, **pin), folder, factory=subprocess_factory("hashing-test-engine"),
                                    identity=IDENTITY)
        made.append(engine)
        return PinnedEmbedder(engine, component, limits or CareLimits())

    yield build
    for engine in made:
        engine.close()


def _passage(embedder: PinnedEmbedder, text: str) -> str:
    recipe = embedder._engine.pin.recipe
    return (recipe.passage_prefix if recipe else "") + text


def _worker(embedder: PinnedEmbedder) -> int | None:
    backend = embedder._engine._backend
    return backend.worker_pid if isinstance(backend, SubprocessModelBackend) else None


def _state(pid: int) -> str:
    """``ended`` also for a process that ended and whose new parent (the init of the system) has not collected it yet."""
    try:
        found = psutil.Process(pid).status()
    except psutil.NoSuchProcess:
        return "ended"
    return "ended" if found == psutil.STATUS_ZOMBIE else found


def _gone(pid: int, seconds: float = 10.0) -> bool:
    until = time.monotonic() + seconds
    while _state(pid) != "ended" and time.monotonic() < until:
        time.sleep(0.05)
    return _state(pid) == "ended"


def test_one_worker_serves_every_question(make: Make) -> None:
    embedder = make()
    first = embedder.embed_query("one")
    pid = _worker(embedder)
    assert pid is not None and embedder.embed_query("one") == first and embedder.embed(["two", "three"])
    assert _worker(embedder) == pid


def test_a_crash_is_a_plain_code_and_the_next_question_has_a_new_worker(make: Make) -> None:
    embedder = make()
    embedder.embed_query("one")
    old = _worker(embedder)
    with pytest.raises(ToolError, match="^MODEL_WORKER_EXITED$"):
        embedder.embed(["__crash__", "two"])
    assert embedder.unavailable() is None and embedder.embed_query("one")
    assert _worker(embedder) not in (None, old)


def test_a_hanging_worker_is_ended(make: Make) -> None:
    embedder = make(timeout_seconds=3.0)
    embedder.embed_query("one")
    old = _worker(embedder)
    started = time.monotonic()
    with pytest.raises(ToolError, match="^LOCAL_MODEL_TIMEOUT$"):
        embedder.embed_query("__sleep__:60")
    assert time.monotonic() - started < 15 and old is not None and _gone(old)
    assert embedder.embed_query("one")


def test_a_worker_that_fails_again_and_again_rests(make: Make) -> None:
    embedder = make(CareLimits(failures=2, passage_failures=1, window_seconds=600))
    for number in range(2):
        with pytest.raises(ToolError, match="MODEL_WORKER_EXITED"):
            embedder.embed_query(f"__crash__{number}")
    assert embedder.unavailable() is None and embedder.embed(["two"])  # an import goes on
    with pytest.raises(ToolError, match="MODEL_WORKER_EXITED"):
        embedder.embed(["__crash__", "two"])
    assert embedder.unavailable() == "MODEL_WORKER_RESTING"
    with pytest.raises(ToolError, match="^MODEL_WORKER_RESTING$"):
        embedder.embed_query("one")
    assert _worker(embedder) is None
    embedder._care.questions._clock = lambda: time.monotonic() + 601
    assert embedder.unavailable() is None and embedder.embed_query("one")


def test_an_import_whose_texts_end_the_worker_does_not_take_the_model_from_the_questions(make: Make) -> None:
    embedder = make(CareLimits(failures=1, passage_failures=2))
    for number in range(2):
        with pytest.raises(ToolError, match="MODEL_WORKER_EXITED"):
            embedder.embed([f"__crash__{number}", "two"])
    with pytest.raises(ToolError, match="^MODEL_WORKER_RESTING$"):
        embedder.embed(["two"])
    assert embedder.embed_query("one")


def test_a_text_that_ends_the_worker_is_skipped_for_good_and_the_others_are_read(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    embedder = make()
    texts = ["one", "__crash__", "two"]
    found, reason = vectors_of(embedder, texts)
    assert sorted(found) == [0, 2] and reason == TEXT_REFUSED
    later = make()  # another start of PADOS
    pid = later.embed_query("one") and _worker(later)
    found, reason = vectors_of(later, texts)
    assert sorted(found) == [0, 2] and reason == TEXT_REFUSED and _worker(later) == pid, "it ended the worker again"
    kept = (later._component.root / FILE).read_text(encoding="utf-8")
    assert "crash" not in kept and later._care.passages.refusal() is None


def test_a_text_that_is_too_slow_twice_is_refused_for_an_hour_only(make: Make) -> None:
    """On a busy computer that happens to a good text."""
    embedder = make(timeout_seconds=2.0)
    embedder.embed_query("one")
    found, reason = vectors_of(embedder, ["__sleep__:4", "one"])
    assert sorted(found) == [1] and reason == TEXT_REFUSED
    assert not (embedder._component.root / FILE).exists() and embedder._refused.any_of([_passage(embedder, "__sleep__:4")])
    assert not make()._refused.any_of([_passage(embedder, "__sleep__:4")])  # the next start knows nothing of it
    embedder._refused._clock = lambda: time.monotonic() + 3601
    assert not embedder._refused.any_of([_passage(embedder, "__sleep__:4")])


def test_a_slow_text_that_ends_the_worker_once_is_not_refused_for_good(tmp_path: Path) -> None:
    texts = RefusedTexts(tmp_path, "m")
    assert not texts.suspected("a", for_now=True) and not texts.suspected("a", for_now=False)
    assert texts.suspected("a", for_now=True) and texts.suspected("a", for_now=False)


def test_a_refused_text_gives_back_every_failure_that_it_caused(make: Make) -> None:
    """The one of the batch that it was in, too: otherwise a few such texts stop the reading of all others."""
    embedder = make(CareLimits(passage_failures=6))
    for number in range(8):
        found, reason = vectors_of(embedder, [f"__crash__{number}", "one"])
        assert sorted(found) == [1] and reason == TEXT_REFUSED
        assert not embedder._care.passages._failed


def test_a_question_that_ends_the_worker_twice_is_not_asked_again(make: Make) -> None:
    embedder = make(CareLimits(failures=3))
    with pytest.raises(ToolError, match="^MODEL_WORKER_EXITED$"):
        embedder.embed_query("__crash__")
    for _ in range(5):
        with pytest.raises(ToolError, match=f"^{TEXT_REFUSED}$"):
            embedder.embed_query("__crash__")
    assert embedder.embed_query("one")


def test_no_text_is_blamed_when_the_model_reads_none(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    embedder = make(CareLimits(passage_failures=6))
    real = embedder._engine.embed
    monkeypatch.setattr(embedder._engine, "embed", lambda texts: real(["__crash__" for _ in texts]))
    found, reason = vectors_of(embedder, ["one", "two", "three"])
    assert not found and reason == "MODEL_WORKER_RESTING"
    assert not (embedder._component.root / FILE).exists()


def test_the_list_goes_with_the_model_and_a_damaged_one_is_no_failure(tmp_path: Path) -> None:
    for content in ("", "[" * 100_000, "[]", '{"model": "another", "texts": ["x"]}', '{"model": "m", "texts": 5}'):
        (tmp_path / FILE).write_text(content, encoding="utf-8")
        assert not RefusedTexts(tmp_path, "m").any_of(["a"])
    texts = RefusedTexts(tmp_path, "m")
    texts.add("a")
    assert texts.any_of(["b", "a"]) and RefusedTexts(tmp_path, "m").any_of(["a"])
    EmbeddingComponent(tmp_path).remove()
    assert not (tmp_path / FILE).exists() and not texts.any_of(["a"])


def test_an_idle_worker_ends_and_comes_back(make: Make) -> None:
    embedder = make(CareLimits(idle_seconds=0.5))
    before = embedder.embed_query("one")
    pid = _worker(embedder)
    assert pid is not None and _gone(pid)
    assert embedder.unavailable() is None and embedder.embed_query("one") == before


def test_an_idle_end_never_hits_a_computation(make: Make) -> None:
    embedder = make(CareLimits(idle_seconds=0.2))
    embedder.embed_query("one")
    assert embedder.embed(["__sleep__:1.5"])  # longer than the idle time


def test_the_queue_is_bounded(make: Make) -> None:
    embedder = make(CareLimits(waiting=2))
    embedder.embed_query("one")
    found: list[str] = []

    def ask() -> None:
        try:
            embedder.embed_query("__sleep__:1")
            found.append("answer")
        except ToolError as exc:
            found.append(exc.code)

    engine, sleeping = embedder._engine, threading.Event()
    threads = [threading.Thread(target=ask) for _ in range(4)]
    with engine._lock:  # the worker is busy with something else
        for thread in threads:
            thread.start()
        while len(found) < 2 and not sleeping.wait(0.02):
            pass
        assert found == ["LOCAL_MODEL_BUSY"] * 2
    for thread in threads:
        thread.join(20)
    assert sorted(found) == ["LOCAL_MODEL_BUSY"] * 2 + ["answer"] * 2


def test_the_worker_ends_with_a_program_that_is_killed(tmp_path: Path) -> None:
    code = ("import sys,time; from pathlib import Path; sys.path.insert(0, sys.argv[2]); import test_search_model_worker as t; "
            "f=Path(sys.argv[1]); b=t.SubprocessModelBackend(t._pin(f), f, engine='hashing-test-engine'); "
            "print(b.worker_pid, flush=True); time.sleep(60)")
    with subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(Path(__file__).parent)], stdout=subprocess.PIPE,
                          text=True) as parent:
        assert parent.stdout is not None
        pid = int(parent.stdout.readline())
        tree = [pid, *(child.pid for child in psutil.Process(pid).children(recursive=True))]
        interpreter = psutil.Process(parent.pid).children()  # behind a launcher of a virtual environment
        for process in [*[item for item in interpreter if item.pid not in tree], psutil.Process(parent.pid)]:
            if "test_search_model_worker" in " ".join(process.cmdline()):
                process.kill()
    assert all(_gone(item) for item in tree), [_state(item) for item in tree]


def test_the_product_never_computes_the_model_in_its_own_process() -> None:
    tree = ast.parse((SRC / "packs" / "knowledge" / "provider.py").read_text(encoding="utf-8"))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
    assert "onnx_embedding" not in names and "subprocess_factory" in names
    assert not hasattr(EmbeddingComponent, "activate")  # what loaded the native engine into the server


def test_the_worker_of_the_product_gets_the_pinned_engine_and_no_copy_of_the_model(tmp_path: Path) -> None:
    component = EmbeddingComponent(tmp_path)
    launch = provider.worker_engine(component)
    assert launch.kind == "onnx"
    if launch.bundle is not None:
        assert launch.bundle == (component.engine_folder, component._engine.tree_sha256 if component._engine else "")
