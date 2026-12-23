# SPDX-License-Identifier: AGPL-3.0-only
"""The retrieval benchmark with Traditional Chinese: the repository's English documents and synthetic Chinese ones
together in one project, with the real import, index and search of ``knowledge_retrieval_benchmark.py``.

``open`` is measured without the lowest accepted similarity, to choose it; ``product`` is what a person gets.

    python scripts/benchmarks/knowledge_multilingual_benchmark.py --database-url <url> --out <file.json>
"""
from __future__ import annotations

import argparse
import json
import platform
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

import knowledge_multilingual_set as multilingual
import knowledge_retrieval_benchmark as retrieval
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url

from pados.project_knowledge import indexing

SETS = {"english": (retrieval.QUESTIONS, retrieval.UNANSWERABLE), **{
    name: (questions, multilingual.UNANSWERABLE) for name, questions in multilingual.SETS.items()}}


def _measured(engine: Engine, project: UUID, names: dict[str, str]) -> dict[str, Any]:
    found = {label: retrieval.measure(engine, project, names, asked=asked, unanswerable=foreign)
             for label, (asked, foreign) in SETS.items()}
    return {label: {key: value for key, value in result.items() if key != "questions"} | {
        "expected_similarities": sorted(round(item["best_expected_similarity"], 3) for item in result["questions"])}
            for label, result in found.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not str(make_url(args.database_url).database).startswith("pados_bench_"):
        raise SystemExit("BENCHMARK_REQUIRES_A_DISPOSABLE_DATABASE pados_bench_*")
    if reason := indexing.LocalEmbedder().unavailable():
        raise SystemExit(f"BENCHMARK_MODEL_UNAVAILABLE {reason}")
    documents = {**retrieval.corpus(), **{name: body.encode() for name, body in multilingual.DOCUMENTS.items()}}
    engine = create_engine(args.database_url)
    with tempfile.TemporaryDirectory(prefix="pados-bench-") as folder:
        project, names, seconds = retrieval.load(engine, Path(folder), documents)
    product, accepted = _measured(engine, project, names), indexing.MINIMUM_SIMILARITY
    indexing.MINIMUM_SIMILARITY = 0.0
    try:
        without = _measured(engine, project, names)
    finally:
        indexing.MINIMUM_SIMILARITY = accepted
    report = {"model": indexing.EMBEDDING_PIN, "documents": len(documents), "minimum_similarity": accepted,
              "import_and_embed_seconds": round(seconds, 1), "platform": platform.platform(), "product": product, "open": without}
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
