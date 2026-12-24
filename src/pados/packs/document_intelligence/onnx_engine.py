# SPDX-License-Identifier: AGPL-3.0-only
"""A small text embedder over ONNX Runtime and Tokenizers, for pins with a ``TextRecipe``.

It exists because FastEmbed does not know the multilingual model and would bring some 25 more packages. The engine runs
inside the PADOS process (the contained model worker is an owner decision, see MODEL_WORKER_ISOLATION.md), so it keeps
what can go wrong small:

* **The hashed bytes are the loaded bytes.** Each pinned file is read once, checked against size and SHA-256, and that
  buffer is given to the engine. Nobody can exchange a file between check and load.
* **No code from the model.** An ONNX graph holds operators only, and no custom operator library is registered. The graph
  itself is pinned by its hash.
* **CPU only**, with the pin's number of threads but at most half of the processors, without spinning threads and without the growing memory arena.
* **One inference at a time** in the whole process.
* **Long texts are read whole.** A text with more tokens than the model takes is cut into windows, and its vector is the
  mean of theirs; a Chinese passage often has twice as many tokens as fit. At most ``MAX_WINDOWS`` are read.
* **Refusal instead of a crash** when the computer has too little free memory to load the model.
"""
from __future__ import annotations

import hashlib
import importlib
import os
import threading
from pathlib import Path
from typing import Any, Final

from pados.packs.document_intelligence.local_models import PROVIDERS, LocalModelError
from pados.packs.document_intelligence.model_pin import ModelPin, TextRecipe

MIB: Final = 1024 * 1024
MAX_WINDOWS: Final = 6  # 2000 characters are at most some 2000 tokens
WINDOW_OVERLAP: Final = 32
_INFERENCE = threading.Lock()


def read_pinned(pin: ModelPin, directory: Path, name: str) -> bytes:
    """The bytes of one pinned file, checked after reading: what is returned is what was verified."""
    item = next(entry for entry in pin.files if entry.path == name)
    try:
        with directory.joinpath(*name.split("/")).open("rb") as handle:
            data = handle.read(item.size + 1)
    except OSError:
        raise LocalModelError("MODEL_FILE_MISSING") from None
    if len(data) != item.size:
        raise LocalModelError("MODEL_FILE_SIZE_MISMATCH")
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise LocalModelError("MODEL_FILE_DIGEST_MISMATCH")
    return data


def assert_memory(pin: ModelPin) -> None:
    import psutil  # type: ignore[import-untyped]  # declared runtime dependency; no stubs are pinned

    if psutil.virtual_memory().available < pin.max_ram_mb * MIB:
        raise LocalModelError("LOCAL_MODEL_MEMORY_LOW", retryable=True)


def _tokenizer(recipe: TextRecipe, data: bytes) -> Any:
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")  # otherwise one thread per processor core
    tokenizer = importlib.import_module("tokenizers").Tokenizer.from_buffer(data)
    tokenizer.enable_truncation(max_length=recipe.max_tokens, stride=min(WINDOW_OVERLAP, recipe.max_tokens // 4))
    tokenizer.enable_padding(pad_id=recipe.pad_id, pad_token=recipe.pad_token)
    return tokenizer


def _session(threads: int, data: bytes) -> Any:
    runtime = importlib.import_module("onnxruntime")
    options = runtime.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = threads, 1
    options.enable_cpu_mem_arena = options.enable_mem_pattern = False
    options.log_severity_level = 4  # fatal only: engine messages could repeat input shapes and paths
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return runtime.InferenceSession(data, sess_options=options, providers=list(PROVIDERS))


class OnnxTextBackend:
    """An ``EmbeddingBackend``: texts (with their prefix) in, one pooled vector per text out."""

    def __init__(self, pin: ModelPin, directory: Path) -> None:
        if pin.recipe is None:
            raise LocalModelError("MODEL_PIN_RECIPE_INVALID")
        assert_memory(pin)
        self._recipe = pin.recipe
        self._numpy = importlib.import_module("numpy")
        self._tokenizer = _tokenizer(pin.recipe, read_pinned(pin, directory, pin.recipe.tokenizer_file))
        self._session = _session(min(pin.threads, max(1, (os.cpu_count() or 2) // 2)), read_pinned(pin, directory, pin.recipe.model_file))
        self._inputs = tuple(item.name for item in self._session.get_inputs())

    def embed(self, documents: list[str], batch_size: int) -> list[list[float]]:
        encoded = self._tokenizer.encode_batch(documents)
        windows = [(index, window) for index, item in enumerate(encoded)
                   for window in (item, *item.overflowing[:MAX_WINDOWS - 1])]
        sums: list[list[float]] = [[] for _ in documents]
        for start in range(0, len(windows), batch_size):  # windows count towards the batch, so memory stays bounded
            part = windows[start:start + batch_size]
            for (index, _), vector in zip(part, self._run([window for _, window in part]), strict=True):
                sums[index] = [a + b for a, b in zip(sums[index], vector, strict=True)] if sums[index] else vector
        return sums  # the caller scales every vector to length one, so a sum is as good as a mean

    def _run(self, encoded: list[Any]) -> list[list[float]]:
        """One unit vector per window."""
        numpy = self._numpy
        mask = numpy.array([item.attention_mask for item in encoded], dtype=numpy.int64)
        known = {"input_ids": numpy.array([item.ids for item in encoded], dtype=numpy.int64),
                 "attention_mask": mask, "token_type_ids": numpy.zeros_like(mask)}
        with _INFERENCE:
            hidden = self._session.run(None, {name: known[name] for name in self._inputs})[0]
        if self._recipe.pooling == "cls":
            pooled = hidden[:, 0]
        else:
            weight = mask[:, :, None].astype(hidden.dtype)
            pooled = (hidden * weight).sum(axis=1) / weight.sum(axis=1).clip(min=1)
        pooled = pooled / numpy.linalg.norm(pooled, axis=1, keepdims=True).clip(min=1e-12)
        return [[float(value) for value in row] for row in pooled]


def onnx_embedding(pin: ModelPin, directory: Path) -> OnnxTextBackend:
    """A ``factory`` for ``PinnedTextEmbedder``."""
    return OnnxTextBackend(pin, directory)
