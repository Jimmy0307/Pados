# SPDX-License-Identifier: AGPL-3.0-only
"""Project knowledge retrieval on this repository's own Markdown documents, with the real import, index and search.

The documents are imported by ``KnowledgeService`` into a disposable database (``--database-url``, name must start with
``pados_bench_``, all migrations applied) and embedded by the pinned local model. One search call returns the keyword
score and the similarity of every candidate, so keyword, dense and hybrid rankings are compared on the same input.

Measured: Success@1/3/5 and MRR@10 of the first passage from an expected document; the best similarity of questions the
documents answer against questions they do not; median latency of a ten-result search.

Limits (also in the output): one author wrote the questions and the expected documents; judgement is per document, not
per passage; technical English only; one computer, CPU. It compares the rankings on THIS set and says nothing about
other collections. The cross-encoder reranker stays SHADOW and is not measured or promoted here.

    python scripts/benchmarks/knowledge_retrieval_benchmark.py --database-url <url> --out <file.json>
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import statistics
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from pados.config import get_settings
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.indexing import LocalEmbedder
from pados.project_knowledge.search import search
from pados.project_knowledge.service import ImportRequest, KnowledgeService

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "pados.knowledge-retrieval-benchmark.v1"
FOLDERS = ("operations", "lifecycle", "sandbox", "resources", "identity", "install", "remote")
ALL = 5000  # more than the candidates of both rankings together
# question -> the documents that answer it. Written before the first measurement.
QUESTIONS: dict[str, tuple[str, ...]] = {
    "How long is audit data kept before it may be purged?": ("lifecycle/RETENTION_MATRIX.md", "lifecycle/DATA_LIFECYCLE_V1.md"),
    "What happens to derived data when a source is deleted?": ("lifecycle/DATA_LIFECYCLE_V1.md",),
    "Which redirect address do I register for Google sign-in?": ("identity/OIDC_SETUP.md",),
    "How do I pair a new browser with the machine?": ("identity/UNIFIED_IDENTITY_SESSION_DESIGN.md",
                                                     "identity/RELEASE_NOTES_IDENTITY_V1.md"),
    "STRIDE analysis of stolen session cookies": ("identity/THREAT_MODEL.md",),
    "Where are my files stored after installation?": ("install/USER_INSTALLATION_GUIDE.md", "install/INSTALLATION_ARCHITECTURE.md"),
    "How can I uninstall PADOS and keep my data?": ("install/USER_INSTALLATION_GUIDE.md", "install/INSTALLATION_ARCHITECTURE.md"),
    "The doctor command shows warnings on a fresh computer. Is that a problem?": ("install/TROUBLESHOOTING.md",),
    "Is npm trusted to authorize anything?": ("install/INSTALLATION_ARCHITECTURE.md",),
    "Can a sandbox mount my home directory?": ("sandbox/ARTIFACT_ONLY_DATA_EXCHANGE.md",),
    "What network access does an isolated sandbox get?": ("sandbox/SANDBOX_NETWORK_PROFILES.md",),
    "Will a local model fit in the memory of my graphics card?": ("resources/RESOURCE_AWARE_PLANNING_V1.md",),
    "Emergency access when the normal remote path is broken": ("remote/BREAK_GLASS_REMOTE_ACCESS.md",),
    "What does the system do when the internet connection drops?": ("remote/INTERMITTENT_CONNECTIVITY_V1.md",
                                                                    "remote/CONNECTIVITY_CLOSURE_V1.md"),
    "Uploading a large file from a phone": ("remote/FILE_STAGING_AND_BULK_TRANSFER.md",),
    "How is a notification delivered after a crash?": ("remote/CONNECTIVITY_CLOSURE_V1.md",),
    "What fields does an error response contain?": ("operations/CONTEXT_AND_ERROR_RUNBOOK.md",),
    "Two workers try to run the same task loop at once": ("operations/DEADLINE_RETRY_IDEMPOTENCY_LEASE.md",),
    "When is it safe to repeat a failed request?": ("operations/DEADLINE_RETRY_IDEMPOTENCY_LEASE.md",
                                                    "operations/RECOVERY_RUNBOOKS.md"),
    "Definition of alive, ready and degraded": ("operations/HEALTH.md", "operations/GLOSSARY.md"),
    "Which counters can Prometheus scrape?": ("operations/METRICS_AND_TRACE.md",),
    "How do I add a new capability pack so it can be operated?": ("operations/PACK_OPERABILITY_CONTRACT.md",),
    "Which checks must have evidence before a release on each platform?": ("operations/RUNTIME_LANE_GATE.md",),
    "Testing in a virtual machine without a network": ("operations/VMWARE_OFFLINE_VALIDATION.md",),
}
UNANSWERABLE = ("How do I bake sourdough bread?", "Who won the 1998 football world cup?", "Best time to plant tulips",
                "Symptoms of iron deficiency", "Train timetable from Lyon to Paris", "Chord progression for a slow blues",
                "How tall is Mount Kilimanjaro?", "Recipe for vegetable curry")


@dataclass(frozen=True)
class _Projects:
    classification: DataClassification

    def level(self, project: UUID) -> DataClassification:
        return self.classification

    def project_into_corpus(self, project: UUID) -> None:
        """The project row was written directly."""


async def _once(data: bytes) -> AsyncIterator[bytes]:
    yield data


def corpus() -> dict[str, bytes]:
    return {path.relative_to(ROOT / "docs").as_posix(): path.read_bytes().replace(b"\r\n", b"\n")
            for folder in FOLDERS for path in sorted((ROOT / "docs" / folder).glob("*.md"))}


def load(engine: Engine, folder: Path, documents: dict[str, bytes],
         level: DataClassification = DataClassification.PUBLIC) -> tuple[UUID, dict[str, str], float]:
    project = uuid4()
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects(id, name, root_path, classification) VALUES (:i, :n, :r, :c)"),
                           {"i": project, "c": level.value, "n": f"benchmark-{project}", "r": f"/benchmark/{project}"})
    service = KnowledgeService(get_settings(), projects=_Projects(level), engine=engine, embedder=LocalEmbedder(), staging_folder=folder)
    names, started = {}, time.perf_counter()
    try:
        for name, data in documents.items():
            job = asyncio.run(service.start_import(str(project), ImportRequest(name.replace("/", "-"), "benchmark"), _once(data)))
            while (state := service.job(str(project), job["id"]))["status"] in {"QUEUED", "RUNNING"}:
                time.sleep(0.05)
            if state["status"] != "SUCCEEDED" or state["outcome"] != "NEW_DOCUMENT":
                raise SystemExit(f"BENCHMARK_IMPORT_FAILED {name} {state['error_code']} {state['outcome']}")
            names[state["document_id"]] = name
    finally:
        service.close()
    return project, names, time.perf_counter() - started


def first_rank(ranking: list[str], expected: tuple[str, ...]) -> int | None:
    return next((position for position, name in enumerate(ranking, start=1) if name in expected), None)


def summary(ranks: list[int | None]) -> dict[str, float]:
    total = len(ranks)
    return {**{f"success_at_{k}": round(sum(1 for r in ranks if r and r <= k) / total, 3) for k in (1, 3, 5)},
            "mrr_at_10": round(sum(1 / r for r in ranks if r and r <= 10) / total, 3)}


def measure(engine: Engine, project: UUID, names: dict[str, str], *,
            asked: Mapping[str, tuple[str, ...]] | None = None, unanswerable: tuple[str, ...] = UNANSWERABLE,
            level: DataClassification = DataClassification.PUBLIC) -> dict[str, Any]:
    """``asked`` and ``unanswerable`` replace the questions about this repository (scripts/acceptance)."""
    embedder = LocalEmbedder()

    def ask(question: str, limit: int) -> dict[str, Any]:
        with Session(engine) as session:
            return search(session, project, question, ceiling=level, project_level=level,
                          embedder=embedder, limit=limit)

    orders: dict[str, Callable[[dict[str, Any]], float | None]] = {
        "keyword": lambda hit: hit["keyword_score"], "dense": lambda hit: hit["similarity"], "hybrid": lambda hit: hit["score"]}
    ranks: dict[str, list[int | None]] = {name: [] for name in orders}
    questions, latencies, answerable = [], [], []
    for question, expected in (QUESTIONS if asked is None else asked).items():
        hits = ask(question, ALL)["results"]
        for name, value in orders.items():
            scored = sorted((hit for hit in hits if value(hit) is not None), key=lambda hit: -(value(hit) or 0))
            ranks[name].append(first_rank([names[hit["document_id"]] for hit in scored], expected))
        answerable.append(max((hit["similarity"] for hit in hits
                               if hit["similarity"] and names[hit["document_id"]] in expected), default=0.0))
        questions.append({"question": question, "expected": expected, "best_expected_similarity": answerable[-1],
                          **{name: values[-1] for name, values in ranks.items()}})
        started = time.perf_counter()
        ask(question, 10)
        latencies.append(time.perf_counter() - started)
    foreign = [max((hit["similarity"] or 0.0 for hit in ask(question, ALL)["results"]), default=0.0) for question in unanswerable]
    return {"rankings": {name: summary(values) for name, values in ranks.items()},
            "similarity": {"expected_document_min": min(answerable), "expected_document_median": statistics.median(answerable),
                           "unanswerable_best_max": max(foreign), "unanswerable_best_median": statistics.median(foreign)},
            "search_ms_median": round(statistics.median(latencies) * 1000, 1), "questions": questions}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not str(make_url(args.database_url).database).startswith("pados_bench_"):
        raise SystemExit("BENCHMARK_REQUIRES_A_DISPOSABLE_DATABASE pados_bench_*")
    if reason := LocalEmbedder().unavailable():
        raise SystemExit(f"BENCHMARK_MODEL_UNAVAILABLE {reason}")
    documents, engine = corpus(), create_engine(args.database_url)
    with tempfile.TemporaryDirectory(prefix="pados-bench-") as folder:
        project, names, seconds = load(engine, Path(folder), documents)
    result = measure(engine, project, names)
    with engine.connect() as connection:
        chunks = connection.execute(text(
            "SELECT count(*) FROM corpus_chunks c JOIN corpus_project_document_versions m USING (document_version_id) "
            "WHERE m.project_id = :p"), {"p": project}).scalar_one()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    digest = hashlib.sha256(b"".join(name.encode() + data for name, data in documents.items())).hexdigest()
    report = {"contract": CONTRACT, "commit": head, "corpus_sha256": digest, "documents": len(documents), "passages": chunks,
              "questions_count": len(QUESTIONS), "model": LocalEmbedder().model, "import_and_embed_seconds": round(seconds, 1),
              "platform": platform.platform(), "measured": datetime.now(UTC).isoformat(), "reranker": "SHADOW, not measured",
              "limits": (__doc__ or "").split("Limits (also in the output): ")[1].split("\n\n")[0].replace("\n", " "), **result}
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("documents", "passages", "rankings", "similarity", "search_ms_median",
                                                   "import_and_embed_seconds")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
