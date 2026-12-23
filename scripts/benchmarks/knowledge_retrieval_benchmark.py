# SPDX-License-Identifier: AGPL-3.0-only
"""Project knowledge retrieval on this repository's own Markdown documents, with the real import, index and search.

The documents are imported by ``KnowledgeService`` into a disposable database (``--database-url``, name must start with
``pados_bench_``, all migrations applied) and embedded by the pinned local model. One search call returns the keyword
score and the similarity of every candidate, so keyword, dense and hybrid rankings are compared on the same input.

Measured: Success@1/3/5 and MRR@10 of the first passage from an expected document; the best similarity of questions the
documents answer against questions they do not; median latency of a ten-result search.

A second set asks long questions, with what a person writes before the question itself. The Chinese ones are about the
Chinese guides and are judged by the section of the best passage, because there are only a few such documents.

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
GUIDE, WORK, AI = "product/OPERATING_GUIDE_zh-TW.md", "product/WORK_MANAGEMENT_GUIDE_zh-TW.md", "product/DOGFOOD_AI_ENABLEMENT_zh-TW.md"
# long question -> document#part of the heading. Written before the first measurement of the long set.
LONG_CHINESE: dict[str, tuple[str, ...]] = {
    "我們部門上週才剛換了新的筆電，同事之間也常常共用同一台電腦，資訊安全的主管很在意這件事，所以我想先確認一下，配對碼的有效時間有多長":
        (f"{GUIDE}#2. 配對登入",),
    "昨天開會的時候主管說以後所有的說明文件都要放進系統裡面，不要再用電子郵件寄來寄去，那麼新增一個檔案的時候，單檔上限是多少":
        (f"{GUIDE}#4. 新增 Markdown",),
    "我是第一次使用這套軟體，之前都是用試算表在追蹤進度，現在專案已經建立好了也有幾份文件，接下來想知道核准之前會不會執行任何東西":
        (f"{GUIDE}#6. 檢視計畫與核准",),
    "上個月離職的同事曾經用自己的瀏覽器登入過，我們擔心他還能看到裡面的資料，請問要怎麼做才能讓那台裝置的所有工作階段結束，也就是撤銷裝置":
        (f"{GUIDE}#12. 登出與撤銷裝置",),
    "磁碟空間最近一直不夠用，我們已經把舊照片都搬到外接硬碟了但是還是跳出警告，想問清理計畫會不會真的刪除東西，稽核紀錄會不會被清掉":
        (f"{GUIDE}#11. 資源與儲存",),
    "公司去年跟外面的廠商簽了合約，他們提供一個人工智慧的服務，法務部門要求我們先弄清楚資料會送到哪裡，所以想問閘道的資料分級預設上限是什麼":
        (f"{GUIDE}#10. 連接 AI",),
    "團隊裡面有五個人，每個人負責的部分都不一樣，有些事情一定要等別人做完才能開始，如果兩個任務互相等待的相依，伺服器會怎麼處理":
        (f"{WORK}#1. 目標與任務",),
    "老闆很喜歡看圖，不喜歡看一長串的文字，上次簡報的時候我們把所有的項目都畫成一張大圖給他看，那心智圖用鍵盤的方向鍵要怎麼走訪節點":
        (f"{WORK}#3. 工作心智圖",),
    "昨天晚上下班之前我啟動了一個檢查，今天早上來看的時候好像卡住了，畫面也沒有什麼變化，超過多久沒有活動的執行會被列在問題與復原":
        (f"{WORK}#6. 問題與復原",),
    "因為我們的作業系統是英文版，新來的同事看不太懂，另外他覺得白色的畫面很刺眼，除了語言與佈景主題之外，設定檔案損壞時會發生什麼事":
        (f"{WORK}#7. 設定",),
    "我們已經把計畫送出去給主管看了，結果客戶臨時又改了需求，所以有幾個任務要重新編輯，請問舊計畫的核准會不會同時撤銷，要不要提出新的修訂":
        (f"{WORK}#2. 計畫與執行",),
    "顯示卡是去年年底買的，記憶體不算大，也不確定能不能跑得動，我們想先在自己的電腦上試試看，請問量測完之後要怎麼把設定檔登錄到模型目錄":
        (f"{AI}#3. 把設定檔登錄到模型目錄",),
}
_BEFORE = ("We moved to a new office last month and several colleagues share one computer now, so I am going through all of our "
           "open points before the meeting with the auditors on Thursday, and my manager asked me to write everything down. ")
LONG_ENGLISH: dict[str, tuple[str, ...]] = {_BEFORE + question: QUESTIONS[question] for question in (
    "How long is audit data kept before it may be purged?", "Which redirect address do I register for Google sign-in?",
    "Can a sandbox mount my home directory?", "Which counters can Prometheus scrape?",
    "How is a notification delivered after a crash?", "Is npm trusted to authorize anything?",
    "Uploading a large file from a phone", "Testing in a virtual machine without a network")}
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


def chinese_corpus() -> dict[str, bytes]:
    return {path.relative_to(ROOT / "docs").as_posix(): path.read_bytes().replace(b"\r\n", b"\n")
            for path in sorted((ROOT / "docs" / "product").glob("*_zh-TW.md"))}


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


def first_rank(ranking: list[tuple[str, str]], expected: tuple[str, ...]) -> int | None:
    """``ranking`` holds document and section; an expected ``document#part`` names a part of the heading as well."""
    wanted = [item.partition("#") for item in expected]
    return next((position for position, (name, section) in enumerate(ranking, start=1)
                 if any(name == document and part in section for document, _, part in wanted)), None)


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
        hits, documents = ask(question, ALL)["results"], {item.partition("#")[0] for item in expected}
        for name, value in orders.items():
            scored = sorted((hit for hit in hits if value(hit) is not None), key=lambda hit: -(value(hit) or 0))
            ranks[name].append(first_rank([(names[hit["document_id"]], hit["section"] or "") for hit in scored], expected))
        answerable.append(max((hit["similarity"] for hit in hits
                               if hit["similarity"] and names[hit["document_id"]] in documents), default=0.0))
        questions.append({"question": question, "expected": expected, "best_expected_similarity": answerable[-1],
                          **{name: values[-1] for name, values in ranks.items()}})
        started = time.perf_counter()
        ask(question, 10)
        latencies.append(time.perf_counter() - started)
    foreign = [max((hit["similarity"] or 0.0 for hit in ask(question, ALL)["results"]), default=0.0) for question in unanswerable] or [0.0]
    return {"rankings": {name: summary(values) for name, values in ranks.items()},
            "similarity": {"expected_document_min": min(answerable), "expected_document_median": statistics.median(answerable),
                           "unanswerable_best_max": max(foreign), "unanswerable_best_median": statistics.median(foreign)},
            "search_ms_median": round(statistics.median(latencies) * 1000, 1), "questions": questions}


def _long(engine: Engine, project: UUID, names: dict[str, str], asked: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    found = measure(engine, project, names, asked=asked, unanswerable=())
    return {"questions_count": len(asked), **{key: found[key] for key in ("rankings", "search_ms_median", "questions")}}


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
        chinese, chinese_names, _ = load(engine, Path(folder), chinese_corpus())
    result = {**measure(engine, project, names), "long_english": _long(engine, project, names, LONG_ENGLISH),
              "long_chinese": _long(engine, chinese, chinese_names, LONG_CHINESE)}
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
    shown = {key: report[key] for key in ("documents", "passages", "rankings", "similarity", "search_ms_median",
                                          "import_and_embed_seconds")}
    print(json.dumps({**shown, "long": {key: report[key]["rankings"] for key in ("long_english", "long_chinese")}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
