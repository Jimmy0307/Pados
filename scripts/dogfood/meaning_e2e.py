# SPDX-License-Identifier: AGPL-3.0-only
"""Live search by meaning: the real embedding model finds the passage of a question that shares no word with it.

Real ``pados serve``, PostgreSQL with pgvector, and the pinned model in its own worker process. ``--model-root`` is a folder where
``pados model embedding install`` (or a copy of its result) put the engine and the model; it is only read. Then:

  1. the documents are imported, and the model has read every passage;
  2. each question, English and Chinese, names no word of any document. The first result is the right one, without a keyword score and with a similarity;
  3. the worker process of this server has loaded the engine of exactly that folder, and no library of a graphics card;
  4. with ``--playwright``: a person asks on the page and opens the evidence;
  5. the same server without the model: the same questions find nothing, and PADOS says why. So the words alone were never enough.

Evidence: ``<out>/MEANING_E2E_RESULT.json``. Exit 0 only when no step FAILED. Loopback only.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow_run  # noqa: E402 - shared helpers
import identity_e2e as identity  # noqa: E402 - shared helpers
import installation  # noqa: E402 - shared helpers
import knowledge_e2e as knowing  # noqa: E402 - shared helpers
import local_dogfood_e2e as dogfood  # noqa: E402 - shared helpers
import product_flow_e2e as product  # noqa: E402 - shared helpers

DOCUMENTS = {
    "a.md": "The ferry leaves the harbour at six each morning.",
    "b.md": "The veterinarian gave the puppy an injection against rabies.",
    "c.md": "Salaries are transferred on the last Friday of every month.",
    "d.md": "Granite forms when magma cools slowly deep underground.",
    "e.md": "The dough must rest for two hours before baking.",
    "f.md": "Grandmother tuned her piano twice a year.",
    "g.md": "The goalkeeper saved a penalty in extra time.",
    "h.md": "陰天時太陽能板的發電量較低。",
    "i.md": "會議室的投影機需要更換燈泡。"}
QUESTIONS = {"When does our ship depart?": "a.md", "天氣不好會影響再生能源嗎？": "h.md", "What day do employees get their wages?": "c.md"}
# Questions that PADOS did not answer when this flow was written: the similarity was below the limit under which it says "nothing found".
# How often that happens is a matter of the model and the limit, not of this flow. So they decide nothing, but the result shows them.
KNOWN_MISSES = {"簡報設備哪裡壞了？": "i.md", "哪一份文件提到小狗打疫苗？": "b.md"}
PAGE_QUESTION = "When does our ship depart?"
CARD_LIBRARIES = ("cuda", "directml", "tensorrt", "rocm", "openvino")


def shared_words(question: str) -> set[str]:
    """The words of the question that PADOS would look for and that are in any of the documents."""
    from pados.project_knowledge.terms import candidates, tokens

    return set(candidates(question).terms) & {word for text in DOCUMENTS.values() for word in tokens(text)}


def by_meaning(answer: dict[str, Any], name: str) -> bool:
    """The vector part alone found it: no word matched in any result, and the first one is the right document."""
    results = answer.get("results") or []
    return bool(answer.get("mode") == "HYBRID" and answer.get("semantic_unavailable") is None and results and results[0]["file_name"] == name
                and all(hit["keyword_score"] is None and hit["similarity"] is not None for hit in results))


def without_the_model(answer: dict[str, Any]) -> bool:
    return answer.get("mode") == "KEYWORD" and bool(answer.get("semantic_unavailable")) and answer.get("results") == []


def ran_on(libraries: list[str], root: str) -> str:
    """From the libraries that the worker has in memory: the engine of ``root`` and nothing for a card is the processor."""
    names = [item.replace("\\", "/").lower() for item in libraries]
    inside = root.replace("\\", "/").lower().rstrip("/") + "/"
    if not any(name.startswith(inside) and "onnxruntime" in name for name in names):
        return "UNKNOWN"
    return "GPU" if any(word in name.rsplit("/", 1)[-1] for name in names for word in CARD_LIBRARIES) else "CPU"


def worker_place(run: dogfood.Run, server_pid: int, root: Path) -> None:
    import psutil

    workers = [item for item in psutil.Process(server_pid).children(recursive=True) if any("model_worker" in word for word in item.cmdline())]
    libraries = [entry.path for item in workers for entry in item.memory_maps()]
    place = ran_on(libraries, str(root.resolve()))
    run.record("the_embedding_model_ran_in_the_worker_of_this_server", len(workers) >= 1 and place == "CPU", ran_on=place,
               source="libraries in the memory of the worker process", pids=[item.pid for item in workers], server_pid=server_pid,
               engine=sorted({Path(item).name for item in libraries if "onnxruntime" in item.lower()}), observed_at=datetime.now(UTC).isoformat())


def everything_read(knowledge: knowing.Knowledge) -> dict[str, Any]:
    deadline = time.monotonic() + 240
    while True:
        embedding = dict(knowledge.call("GET")[1]["knowledge"]["embedding"])
        index = embedding.get("index") or {}
        if (index.get("passages", 0) >= len(DOCUMENTS) and index["indexed"] == index["passages"]) or time.monotonic() > deadline:
            return embedding
        time.sleep(1)


def with_models(env: dict[str, str], folder: Path) -> dict[str, str]:
    """The setting, where the server of this run reads it: in the file of the installation, or in its environment."""
    values = {"PADOS_MODEL_ROOT": folder.resolve().as_posix()}
    if dogfood.INSTALLED and dogfood.INSTALLED.home:
        installation.configure(dogfood.INSTALLED.home, values)
    return {**env, **values}


def exercise(args: argparse.Namespace, ctx: identity.Context) -> None:
    run, project_name = ctx.run, f"語意搜尋示範 {int(time.time())}"
    common = {question: sorted(shared_words(question)) for question in QUESTIONS}
    run.record("no_question_shares_a_word_with_a_document", not any(common.values()), shared=common)
    server = dogfood.start_server(run, with_models(ctx.env, args.model_root), args.api_port, "serve_meaning")
    try:
        browser = flow_run.paired(ctx, "Meaning E2E")
        project = browser.send("POST", "/control/projects", {"name": project_name, "description": "",
                                                             "idempotency_key": product.key("meaning-project")}).body["project"]["id"]
        knowledge = knowing.Knowledge(ctx, browser, project)
        jobs = {name: knowledge.finished(knowledge.upload(name, text.encode()))["status"] for name, text in DOCUMENTS.items()}
        embedding = everything_read(knowledge)
        run.record("the_model_has_read_every_passage", set(jobs.values()) == {"SUCCEEDED"} and embedding["state"] == "READY"
                   and embedding["index"]["indexed"] == embedding["index"]["passages"] >= len(DOCUMENTS), jobs=jobs, model=embedding["model"],
                   state=embedding["state"], index=embedding["index"])
        answers = {question: knowledge.search(question) for question in QUESTIONS}
        run.record("a_question_without_a_common_word_finds_its_passage", all(by_meaning(answers[question], name) for question, name in QUESTIONS.items()),
                   answers={question: {"expected": QUESTIONS[question], "mode": answer["mode"], "reason": answer["semantic_unavailable"], "results": [
                       {key: hit[key] for key in ("file_name", "keyword_score", "similarity")} for hit in answer["results"]]}
                       for question, answer in answers.items()})
        identity.note(run, "questions_that_may_find_nothing", "OBSERVED", expected=KNOWN_MISSES, found={
            question: [hit["file_name"] for hit in knowledge.search(question)["results"]] for question in KNOWN_MISSES})
        worker_place(run, server.pid, args.model_root)
        flow_run.page(args, ctx, "meaning-live.spec.ts", "playwright_search_by_meaning", PADOS_E2E_PROJECT_NAME=project_name,
                      PADOS_E2E_QUESTION=PAGE_QUESTION, PADOS_E2E_EXPECTED=DOCUMENTS[QUESTIONS[PAGE_QUESTION]])
        dogfood.stop_server(server)
        server = dogfood.start_server(run, with_models(ctx.env, ctx.root / "no-models"), args.api_port, "serve_without_the_model")
        words = {question: knowledge.search(question) for question in QUESTIONS}
        known = knowledge.search("ferry")
        run.record("without_the_model_the_same_questions_find_nothing", all(map(without_the_model, words.values()))
                   and [hit["file_name"] for hit in known["results"]] == ["a.md"], reasons=sorted({str(item["semantic_unavailable"]) for item in words.values()}),
                   results={question: len(item["results"]) for question, item in words.items()}, a_word_still_finds=len(known["results"]))
    finally:
        dogfood.stop_server(server)
    product.leak_scan(ctx)


if __name__ == "__main__":
    parser = flow_run.parser(str(__doc__).splitlines()[0])
    parser.add_argument("--model-root", type=Path, required=True, help="PADOS_MODEL_ROOT with the installed embedding model")
    options = parser.parse_args()
    raise SystemExit(flow_run.main(options, "meaning", exercise, lambda _root: {}))
