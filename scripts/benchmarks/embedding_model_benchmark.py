# SPDX-License-Identifier: AGPL-3.0-only
"""Compare pinned multilingual embedding models on the same passages: quality, similarity limits, speed and memory.

One model per run and per process, so nothing of another model stays in memory. The passages are the units that the real
import makes of this repository's English documents and of ``knowledge_multilingual_set``. Ranking is by similarity
alone, in memory; ``knowledge_retrieval_benchmark.py`` measures the real search with the chosen model.

    python scripts/benchmarks/embedding_model_benchmark.py --model e5-small --folder <its files> --out <file.json>

The files are the ones named in ``CANDIDATES``, at the pinned revision; they are verified before use, never downloaded.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import knowledge_multilingual_set as multilingual
import knowledge_retrieval_benchmark as retrieval
import psutil  # type: ignore[import-untyped]

from pados.packs.document_intelligence.model_pin import ModelFile, ModelPin, ModelRole, TextRecipe
from pados.packs.document_intelligence.onnx_engine import onnx_embedding
from pados.project_knowledge.parsers import parse

MIB = 1024 * 1024
BATCH = 16


def _pin(name: str, repository: str, revision: str, license_id: str, dimension: int, recipe: TextRecipe,
         *files: tuple[str, int, str]) -> ModelPin:
    return ModelPin(pin_id=name, role=ModelRole.EMBEDDING, engine="onnx", model_name=repository, source_repo=repository,
                    revision=revision, license_spdx=license_id, dimension=dimension, recipe=recipe,
                    files=tuple(ModelFile(path=path, size=size, sha256=digest) for path, size, digest in files),
                    max_batch=BATCH, max_input_chars=2000, timeout_seconds=120, threads=2, max_ram_mb=2048)


def _recipe(model: str, pooling: Any, *, query: str = "", passage: str = "", tokens: int = 512, pad: str = "<pad>",
            pad_id: int = 1) -> TextRecipe:
    return TextRecipe(model_file=model, tokenizer_file="tokenizer.json", pooling=pooling, query_prefix=query,
                      passage_prefix=passage, max_tokens=tokens, pad_id=pad_id, pad_token=pad)


_E5_TOKENIZER = ("tokenizer.json", 17082730, "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39")
CANDIDATES: dict[str, ModelPin] = {pin.pin_id: pin for pin in (
    _pin("bge-small-en", "Qdrant/bge-small-en-v1.5-onnx-Q", "aa8f8b060edb00e03bfdd08813a2949946c8ba55", "MIT", 384,
         _recipe("model_optimized.onnx", "cls", pad="[PAD]", pad_id=0),
         ("model_optimized.onnx", 66465124, "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431"),
         ("tokenizer.json", 711396, "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66")),
    _pin("e5-small", "intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3", "MIT", 384,
         _recipe("onnx/model_qint8_avx512_vnni.onnx", "mean", query="query: ", passage="passage: "),
         ("onnx/model_qint8_avx512_vnni.onnx", 118346824, "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88"),
         _E5_TOKENIZER),
    _pin("e5-small-u8", "Xenova/multilingual-e5-small", "761b726dd34fb83930e26aab4e9ac3899aa1fa78", "MIT", 384,
         _recipe("onnx/model_quantized.onnx", "mean", query="query: ", passage="passage: "),
         ("onnx/model_quantized.onnx", 118308185, "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
         _E5_TOKENIZER),
    _pin("minilm-l12", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
         "e8f8c211226b894fcb81acc59f3b34ba3efd5f42", "Apache-2.0", 384,
         _recipe("onnx/model_quint8_avx2.onnx", "mean", tokens=128),
         ("onnx/model_quint8_avx2.onnx", 118453870, "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f"),
         ("tokenizer.json", 9081518, "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8")),
    _pin("arctic-m-v2", "Snowflake/snowflake-arctic-embed-m-v2.0", "95c2741480856aa9666782eb4afe11959938017f",
         "Apache-2.0", 768, _recipe("onnx/model_int8.onnx", "cls", query="query: "),
         ("onnx/model_int8.onnx", 310916060, "03d923bb1850ebdccb068e2f3abd8aa43fe81c50d07d037ef103fe3d0fb78e3b"),
         ("tokenizer.json", 17083009, "f1cc44ad7faaeec47241864835473fd5403f2da94673f3f764a77ebcb0a803ec")),
)}


def passages() -> list[tuple[str, str]]:
    """(document, text) of every unit, as the import would store it."""
    documents = {**retrieval.corpus(), **{name: body.encode() for name, body in multilingual.DOCUMENTS.items()}}
    return [(name, " ".join(unit.text.split())) for name, data in documents.items()
            for unit in parse("markdown", data).units if unit.text.strip()]


def _unit(vector: Sequence[float]) -> list[float]:
    norm = sum(value * value for value in vector) ** 0.5
    return [value / norm for value in vector]


def _vectors(backend: Any, texts: list[str], batch: int) -> list[list[float]]:
    return [_unit(vector) for start in range(0, len(texts), batch)
            for vector in backend.embed(texts[start:start + batch], batch)]


def _score(question: Sequence[float], stored: Sequence[tuple[str, Sequence[float]]]) -> list[tuple[str, float]]:
    best: dict[str, float] = {}
    for name, vector in stored:
        value = sum(a * b for a, b in zip(question, vector, strict=True))
        best[name] = max(best.get(name, -1.0), value)
    return sorted(best.items(), key=lambda item: -item[1])


def measure(pin: ModelPin, folder: Path) -> dict[str, Any]:
    process, started = psutil.Process(), time.perf_counter()
    before = process.memory_info().rss
    backend = onnx_embedding(pin, folder)
    load, recipe, texts = time.perf_counter() - started, pin.recipe, passages()
    assert recipe is not None
    started = time.perf_counter()
    vectors = _vectors(backend, [recipe.passage_prefix + body[:2000] for _, body in texts], BATCH)
    indexed = time.perf_counter() - started
    stored = list(zip([name for name, _ in texts], vectors, strict=True))
    sets: Mapping[str, Mapping[str, tuple[str, ...]]] = {"english": retrieval.QUESTIONS, **multilingual.SETS}
    result: dict[str, Any] = {}
    right: list[float] = []
    latencies: list[float] = []
    for label, questions in sets.items():
        ranks: list[int | None] = []
        for question, expected in questions.items():
            started = time.perf_counter()
            (vector,) = _vectors(backend, [recipe.query_prefix + question], 1)
            latencies.append(time.perf_counter() - started)
            order = _score(vector, stored)
            ranks.append(next((place for place, (name, _) in enumerate(order, start=1) if name in expected), None))
            right.append(max(value for name, value in order if name in expected))
        result[label] = {"questions": len(ranks), **retrieval.summary(ranks)}
    foreign = [_score(_vectors(backend, [recipe.query_prefix + question], 1)[0], stored)[0][1]
               for question in (*retrieval.UNANSWERABLE, *multilingual.UNANSWERABLE)]
    memory = process.memory_info()
    return {"model": pin.pin_id, "source": pin.source_repo, "revision": pin.revision, "license": pin.license_spdx,
            "dimension": pin.dimension, "bytes": sum(item.size for item in pin.files), "passages": len(texts), "quality": result,
            "similarity": {"right": sorted(round(value, 3) for value in right),
                           "unanswerable": sorted((round(value, 3) for value in foreign), reverse=True)},
            "load_seconds": round(load, 2), "passages_per_second": round(len(texts) / indexed, 1),
            "query_ms_median": round(statistics.median(latencies) * 1000, 1),
            "peak_memory_mb": round((getattr(memory, "peak_wset", memory.rss) - before) / MIB)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--model", required=True, choices=sorted(CANDIDATES))
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    report = {**measure(CANDIDATES[args.model], args.folder), "platform": platform.platform()}
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "similarity"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
