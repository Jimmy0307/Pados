# SPDX-License-Identifier: AGPL-3.0-only
"""Would a second ordering by the installed embedding model improve the search? Measured on a public question set.

The set is the development part of DRCD (Delta Reading Comprehension Dataset, https://github.com/DRCKnowledgeTeam/DRCD,
CC BY-SA 3.0): Traditional Chinese Wikipedia paragraphs with questions that people wrote. It is not part of this
repository: download ``DRCD_dev.json`` yourself; the file is checked against ``SHA256``. Every n-th paragraph becomes a
document, evenly over the file, and its first question is asked. The right answer is that document.

Compared on the same questions: the order people get (keywords and similarity joined), and the first ``--pool`` of those
results ordered again by similarity to the question. The same model made the similarity that the joined order already uses,
so this measures an ordering, not an independent second model. A cross-encoder is not measured: PADOS can not install one.

Limits (also in the output): questions were written while reading the paragraph, so they share its words, which favours
keywords; one right paragraph per question, although another may answer it too; Chinese only; one computer, CPU.
Nothing is switched by this script: the reranker stays SHADOW, and the owner decides.

    python scripts/benchmarks/knowledge_rerank_benchmark.py --database-url <url> --set DRCD_dev.json --out <file.json>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import knowledge_retrieval_benchmark as retrieval
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.project_knowledge import indexing
from pados.project_knowledge.search import search

SHA256 = "e236df03861ba241bd7b29628cd48b3b8e339c60137e041a4358b5320ed61928"
PUBLIC = DataClassification.PUBLIC


def questions(path: Path, count: int) -> dict[str, tuple[str, str]]:
    """Paragraph id to its text and its first question, evenly over the file."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit("BENCHMARK_SET_IS_NOT_THE_PINNED_FILE")
    found = [item for article in json.loads(data)["data"] for item in article["paragraphs"]]
    step = max(1, len(found) // count)
    return {item["id"]: (item["context"], item["qas"][0]["question"]) for item in found[::step][:count]}


def reranked(order: list[str], similarity: dict[str, float], pool: int) -> list[str]:
    """The first ``pool`` by similarity; equal ones keep their place, and what follows the pool is not touched."""
    return sorted(order[:pool], key=lambda name: -similarity.get(name, 0.0)) + order[pool:]


def sign_test(better: int, worse: int) -> float:
    """Two-sided: how often chance alone gives a difference at least this one-sided."""
    total, least = better + worse, min(better, worse)
    return min(1.0, 2 * sum(math.comb(total, k) for k in range(least + 1)) / 2**total)


def _documents(engine: Engine, project: UUID, names: dict[str, str], question: str, limit: int) -> list[tuple[str, float]]:
    with Session(engine) as session:
        hits = search(session, project, question, ceiling=PUBLIC, project_level=PUBLIC, embedder=indexing.LocalEmbedder(),
                      limit=limit)["results"]
    best: dict[str, float] = {}
    for hit in hits:  # one place for a document, however many of its passages were found
        name = names[hit["document_id"]]
        best[name] = max(best.get(name, 0.0), hit["similarity"] or 0.0)
    return list(best.items())


def _all_similarities(engine: Engine, project: UUID, names: dict[str, str], question: str) -> dict[str, float]:
    """Without the lowest accepted similarity, so a result that only keywords found has its similarity as well."""
    accepted, indexing.MINIMUM_SIMILARITY = indexing.MINIMUM_SIMILARITY, 0.0
    try:
        return dict(_documents(engine, project, names, question, retrieval.ALL))
    finally:
        indexing.MINIMUM_SIMILARITY = accepted


def _place(order: list[str], wanted: str) -> int | None:
    return order.index(wanted) + 1 if wanted in order else None


def measure(engine: Engine, project: UUID, names: dict[str, str], asked: dict[str, tuple[str, str]], pool: int) -> dict[str, Any]:
    joined, second = [], []
    for wanted, (_, question) in asked.items():
        order = [name for name, _ in _documents(engine, project, names, question, retrieval.ALL)]
        joined.append(_place(order, wanted))
        second.append(_place(reranked(order, _all_similarities(engine, project, names, question), pool), wanted))
    far = len(asked) + 1
    pairs = [(before or far, after or far) for before, after in zip(joined, second, strict=True)]
    better, worse = sum(after < before for before, after in pairs), sum(after > before for before, after in pairs)
    return {"joined": retrieval.summary(joined), "reranked": retrieval.summary(second), "better": better, "worse": worse,
            "same": len(pairs) - better - worse, "sign_test_p": round(sign_test(better, worse), 4),
            "places": [{"id": name, "joined": before, "reranked": after}
                       for name, before, after in zip(asked, joined, second, strict=True)]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--set", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--documents", type=int, default=300)
    parser.add_argument("--pool", type=int, default=20)
    args = parser.parse_args(argv)
    if not str(make_url(args.database_url).database).startswith("pados_bench_"):
        raise SystemExit("BENCHMARK_REQUIRES_A_DISPOSABLE_DATABASE pados_bench_*")
    if reason := indexing.LocalEmbedder().unavailable():
        raise SystemExit(f"BENCHMARK_MODEL_UNAVAILABLE {reason}")
    asked, engine = questions(args.set, args.documents), create_engine(args.database_url)
    with tempfile.TemporaryDirectory(prefix="pados-bench-") as folder:
        project, names, seconds = retrieval.load(engine, Path(folder), {f"{name}.md": body.encode() for name, (body, _) in asked.items()})
    names = {document: name.removesuffix(".md") for document, name in names.items()}
    report = {"set": "DRCD_dev.json", "set_sha256": SHA256, "licence": "CC-BY-SA-3.0", "documents": len(asked), "pool": args.pool,
              "model": indexing.EMBEDDING_PIN, "minimum_similarity": indexing.MINIMUM_SIMILARITY,
              "import_and_embed_seconds": round(seconds, 1), "platform": platform.platform(), "measured": datetime.now(UTC).isoformat(),
              "reranker": "SHADOW", "limits": (__doc__ or "").split("Limits (also in the output): ")[1].split("\nNothing")[0].replace("\n", " "),
              **measure(engine, project, names, asked, args.pool)}
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "places"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
