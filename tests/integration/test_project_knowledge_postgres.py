# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""Project knowledge on a real database: import, versions, search, reindex, relationships, removal and recovery.

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database migrated to every head).
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.project_knowledge import jobs as job_rows
from pados.project_knowledge import search as search_module
from pados.project_knowledge import service as service_module
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import PARSER_VERSION, OcrSettings
from pados.project_knowledge.extraction import extract as real_extract
from pados.project_knowledge.relationships import NewRelationship, RelationshipType
from pados.project_knowledge.service import ImportRequest, KnowledgeService
from pados.project_knowledge.tools import TEXT_REFUSED, ToolError
from pados.work_kinds.inputs import InputRefused
from tests.elevated import RUNS_AS_ADMINISTRATOR, elevated
from tests.integration.project_knowledge_support import WordEmbedder, add, new_project, service, start
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture
from tests.packs.drawings import drawing_files as dxf
from tests.project_knowledge.files import cell, docx, paragraph, pptx, shape, xlsx
from tests.unit.test_p2_11_pdf_isolation import text_pdf
from tests.work_kinds.test_work_kinds import body, bound, write

LEVEL = DataClassification


def _find(knowledge: KnowledgeService, project: str, query: str, ceiling: LEVEL = LEVEL.RESTRICTED) -> dict[str, Any]:
    return knowledge.search(project, query, ceiling=ceiling, limit=10)


def _one(engine: Engine, sql: str, **values: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), values).scalar()


def _code(call: Any) -> str:
    with pytest.raises(KnowledgeError) as caught:
        call()
    return caught.value.code


@pytest.mark.parametrize(("name", "build", "kind", "label"), [
    ("a.md", lambda w: f"# Top\n\nThe {w} is here.", "lines", "L1-3"),
    ("a.txt", lambda w: f"first\nThe {w} is here.", "lines", "L1-2"),
    ("a.html", lambda w: f"<html><body><p>The {w} is here.</p></body></html>", "lines", "L1"),
    ("a.docx", lambda w: docx(paragraph(f"The {w} is here.")), "blocks", "block 1"),
    ("a.pptx", lambda w: pptx(("", shape(f"The {w} is here.", "body"))), "slide", "slide 1 (speaker notes)"),
    ("a.xlsx", lambda w: xlsx(f'<row r="1">{cell("A1", w)}</row>'), "cells", "Data!A1"),
    ("a.csv", lambda w: f"name,value\n{w},1\n", "cells", None),
    ("a.json", lambda w: '{"outer": {"inner": "' + w + '"}}', "json", None),
    ("a.pdf", lambda w: text_pdf([f"The {w} is here."]), "page", "p. 1"),
])
def test_every_text_format_is_found_and_its_evidence_opens_the_anchor(
        engine: Engine, tmp_path: Path, name: str, build: Any, kind: str, label: str | None) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    job = add(knowledge, project, name, build(word))
    assert (job["status"], job["outcome"], job["error_code"]) == ("SUCCEEDED", "NEW_DOCUMENT", None)
    [hit] = _find(knowledge, project, word)["results"]
    assert hit["anchor"]["kind"] == kind and word in hit["quote"]
    assert label is None or hit["anchor_label"] == label
    shown = knowledge.evidence(project, hit["evidence_id"])
    assert word in shown["quote"] and shown["text"][shown["start"]:shown["end"]] == shown["quote"]
    page = knowledge.unit(project, hit["document_id"], hit["version"], hit["unit"])
    assert page["text"] == shown["text"] and hit["evidence_id"] in {span["id"] for span in page["evidence"]}
    assert list(tmp_path.iterdir()) == []  # the staged copy is gone


def test_new_bytes_are_a_new_version_and_old_evidence_stays_valid(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    old, new = f"old{uuid4().hex}", f"new{uuid4().hex}"
    document = add(knowledge, project, "plan.md", f"The {old} plan.")["document_id"]
    evidence = _find(knowledge, project, old)["results"][0]["evidence_id"]
    job = add(knowledge, project, "plan-2.md", f"The {new} plan.", target=document)
    assert (job["outcome"], job["document_id"]) == ("NEW_VERSION", document)
    detail = knowledge.document(project, document)
    assert [(v["ordinal"], v["file_name"]) for v in detail["versions"]] == [(2, "plan-2.md"), (1, "plan.md")]
    assert old not in str(_find(knowledge, project, old)["results"])  # search answers from the newest version
    kept = knowledge.evidence(project, evidence)
    assert old in kept["quote"] and (kept["version"], kept["is_latest_version"]) == (1, False)


def test_the_same_bytes_twice_in_one_project_point_at_the_own_document(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), f"body {uuid4()}"
    first = add(knowledge, project, "a.md", body)
    again = add(knowledge, project, "b.md", body)
    assert (again["status"], again["error_code"], again["retryable"]) == (
        "FAILED", "KNOWLEDGE_ALREADY_IN_PROJECT", False)
    assert again["document_id"] == first["document_id"] and list(tmp_path.iterdir()) == []


class _OfProject:
    """The documents of one project for ``bind`` and for the step that runs after the approval."""

    def __init__(self, knowledge: KnowledgeService, project: str) -> None:
        self.knowledge, self.project = knowledge, project

    def exact_version(self, project_id: str, document_id: str, version: int) -> dict[str, Any]:
        return self.knowledge.exact_version(self.project, document_id, version)


def _approved(knowledge: KnowledgeService, project: str, kind: str, field: str, document: str) -> tuple[str, Any]:
    reader: Any = _OfProject(knowledge, project)
    return body(kind, bound(kind, {field: [{"document_id": document, "version": 1}], **({"language": "en"} if field == "drawing" else {})}, reader)), reader


def test_the_exact_cells_and_lines_are_stored_and_never_shown_as_an_anchor(engine: Engine, tmp_path: Path) -> None:
    """The version is written out: a new reader of drawings may not take the cells and lines of other files away."""
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    for name, data, source in (
            ("t.csv", f'a,b\n"{word} | b: 7",\n', {"separator": ",", "certain": True,
                                                         "lines": f'a,b\n"{word} | b: 7",\n'}),
            ("t.md", f"\n# T\n\n    {word}  x\n", f"# T\n\n    {word}  x\n")):
        document = add(knowledge, project, name, data)["document_id"]
        found = knowledge.exact_version(project, document, 1)
        assert [unit["source"] for unit in found["units"]] == [source]
        assert found["source_sha256"] and all("source_record" not in unit["anchor"] for unit in found["units"])
        assert knowledge.document(project, document)["versions"][0]["parser_version"] == "pados-knowledge-3"
        assert write(tmp_path, *_approved(knowledge, project, "DOCUMENT_TO_MARKDOWN", "documents", document))["documents"]["documents"][0]["document_id"] == document
    hits = _find(knowledge, project, word)["results"]
    shown = [knowledge.evidence(project, hit["evidence_id"]) for hit in hits]
    pages = [knowledge.unit(project, hit["document_id"], hit["version"], hit["unit"]) for hit in hits]
    assert len(hits) == 2 and "source_record" not in str([hits, shown, pages])


def test_a_drawing_keeps_its_record_and_a_moved_line_is_a_new_version(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"

    def made(x: int) -> bytes:
        return dxf.text(dxf.drawing([dxf.words("1", word), dxf.line("2", 0, 0, x, 1), dxf.entity("3DSOLID", "3")]))

    first = add(knowledge, project, "p.dxf", made(5))
    second = add(knowledge, project, "p.dxf", made(9), target=first["document_id"])
    assert (first["warnings"], second["outcome"]) == (["NOT_READ:solids"], "NEW_VERSION")
    old, new = (knowledge.exact_version(project, first["document_id"], number) for number in (1, 2))
    assert old["text_sha256"] == new["text_sha256"] and old["source_sha256"] != new["source_sha256"]
    assert [found["units"][0]["source"]["drawing"]["extents"]["calculated"][2] for found in (old, new)] == [5, 9]
    hit = _find(knowledge, project, word)["results"][0]
    shown = knowledge.evidence(project, hit["evidence_id"])
    assert (hit["version"], hit["anchor_label"]) == (2, "model space, layer 0, handle 1") and word in shown["quote"]
    assert "pados.drawing" not in str([hit, shown])


def _as_an_earlier_parser_left_it(engine: Engine, project: str, change: str = "", version: int = 1) -> None:
    with engine.begin() as connection:
        connection.execute(text(
            f"UPDATE corpus_pages x SET anchor = x.anchor - 'source_record' {change} FROM corpus_project_document_versions m "
            "WHERE m.document_version_id = x.document_version_id AND m.project_id = :p"), {"p": project})
        connection.execute(text("UPDATE corpus_project_document_versions SET parser_version = :v, warnings = '[]' "
                                "WHERE project_id = :p"), {"p": project, "v": f"pados-knowledge-{version}"})


@pytest.mark.parametrize("version", [1, 2])
def test_importing_an_old_file_again_adds_its_cells_and_changes_nothing_else(engine: Engine, tmp_path: Path, version: int) -> None:
    knowledge, project, other = service(engine, tmp_path), new_project(engine), new_project(engine)
    data = xlsx(f'<row r="1">{cell("A1", str(uuid4()))}</row><row r="2" hidden="1">{cell("A2", "2")}</row>')
    first = add(knowledge, project, "t.xlsx", data)["document_id"]
    whole = knowledge.exact_version(project, first, 1)
    assert whole["warnings"] == ["HIDDEN_ROWS_INCLUDED:1"]
    _as_an_earlier_parser_left_it(engine, project, version=version)
    before = knowledge.exact_version(project, first, 1)
    assert before["source_sha256"] is None and before["text_sha256"] == whole["text_sha256"]
    # Another project imports the same file. The first one must not see that, not even through its own old version.
    second = add(knowledge, other, "t.xlsx", data)
    assert (second["outcome"], second["warnings"][0]) == ("NEW_DOCUMENT", "HIDDEN_ROWS_INCLUDED:1")
    assert knowledge.exact_version(other, second["document_id"], 1)["source_sha256"] == whole["source_sha256"]
    assert knowledge.exact_version(project, first, 1) == before
    again = add(knowledge, project, "t.xlsx", data)
    assert (again["status"], again["outcome"], again["document_id"], again["warnings"][:2]) == (
        "SUCCEEDED", "READ_AGAIN", first, ["HIDDEN_ROWS_INCLUDED:1", "READ_AGAIN"])
    assert knowledge.exact_version(project, first, 1) == whole
    assert knowledge.document(project, first)["versions"][0]["parser_version"] == PARSER_VERSION
    assert add(knowledge, project, "t.xlsx", data)["error_code"] == "KNOWLEDGE_ALREADY_IN_PROJECT"


def test_importing_a_drawing_again_replaces_the_record_of_an_earlier_reader(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    data = dxf.text(dxf.drawing([dxf.words("1", f"w{uuid4().hex}")]))
    first = add(knowledge, project, "p.dxf", data)["document_id"]
    whole = knowledge.exact_version(project, first, 1)
    approved = _approved(knowledge, project, "DRAWING_REPORT", "drawing", first)
    assert "refused" not in write(tmp_path, *approved)
    old = json.dumps({"source_record": {"drawing": {"schema": "pados.drawing/v2"}, "texts": []}})
    _as_an_earlier_parser_left_it(engine, project, f"|| CAST('{old}' AS jsonb)".replace(":", "\\:"), version=3)
    assert knowledge.exact_version(project, first, 1)["source_sha256"] is None
    assert write(tmp_path, *approved)["refused"] == "WORK_DOCUMENT_IMPORT_AGAIN"
    with pytest.raises(InputRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
        _approved(knowledge, project, "DRAWING_REPORT", "drawing", first)
    assert add(knowledge, project, "p.dxf", data)["outcome"] == "READ_AGAIN"
    assert "refused" not in write(tmp_path, *approved)
    assert knowledge.exact_version(project, first, 1) == whole
    assert whole["units"][0]["source"]["drawing"]["schema"] == "pados.drawing/v3"


def test_a_file_that_is_read_differently_now_becomes_a_new_version(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, other = service(engine, tmp_path), new_project(engine), new_project(engine)
    word = f"w{uuid4().hex}"
    data = xlsx(f'<row r="1">{cell("A1", word)}</row>')
    first = add(knowledge, project, "t.xlsx", data)["document_id"]
    evidence = _find(knowledge, project, word)["results"][0]["evidence_id"]
    _as_an_earlier_parser_left_it(engine, project, ", normalized_text = x.normalized_text || ' 0'")
    again = add(knowledge, project, "t.xlsx", data)
    assert (again["status"], again["outcome"], again["document_id"], again["warnings"][0]) == (
        "SUCCEEDED", "NEW_VERSION", first, "READ_DIFFERENTLY")
    old, new = (knowledge.exact_version(project, first, number) for number in (1, 2))
    assert (old["source_sha256"], old["units"][0]["text"], old["sha256"]) == (None, f"A1: {word} 0", new["sha256"])
    assert new["source_sha256"] and new["units"][0]["text"] == f"A1: {word}"
    assert knowledge.evidence(project, evidence)["version"] == 1
    assert add(knowledge, project, "t.xlsx", data)["error_code"] == "KNOWLEDGE_ALREADY_IN_PROJECT"
    third = add(knowledge, other, "t.xlsx", data)  # gets the new reading, never the old one
    assert third["outcome"] == "NEW_DOCUMENT" and "READ_DIFFERENTLY" not in third["warnings"]
    assert knowledge.exact_version(other, third["document_id"], 1)["source_sha256"] == new["source_sha256"]


def test_the_digest_of_the_cells_names_the_sheet(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    digests = [knowledge.exact_version(project, add(knowledge, project, f"{sheet}.xlsx", xlsx(
        f'<row r="1">{cell("A1", word)}</row>', sheet=sheet))["document_id"], 1)["source_sha256"] for sheet in ("Data", "Other")]
    assert all(digests) and len(set(digests)) == 2


@pytest.mark.parametrize(("name", "data", "code"), [
    ("broken.docx", b"PK\x03\x04 not a zip", "KNOWLEDGE_FILE_MALFORMED"),
    ("broken.json", b"{", "KNOWLEDGE_FILE_MALFORMED"),
    ("empty.md", b"  \n", "KNOWLEDGE_NO_TEXT"),
    ("scan.png", b"\x89PNG\r\n\x1a\n0000", "OCR_ENGINE_NOT_INSTALLED"),
])
def test_a_bad_file_fails_with_a_stable_code_and_stores_nothing(
        engine: Engine, tmp_path: Path, name: str, data: bytes, code: str) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    job = add(knowledge, project, name, data)
    assert (job["status"], job["error_code"]) == ("FAILED", code)
    assert knowledge.list_documents(project, archived=False, limit=10, offset=0)["total"] == 0
    assert bool(list(tmp_path.iterdir())) == job["retryable"]  # kept only while the same import can be tried again


def test_pages_without_text_are_told_with_the_import_the_version_and_the_quotation(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    told = ["NO_TEXT_ON_PAGES:3:2,4-5"]
    job = add(knowledge, project, "report.pdf", text_pdf([f"first {word}", "", "third", "", ""]))
    if elevated():
        assert (job["status"], job["error_code"]) == ("FAILED", RUNS_AS_ADMINISTRATOR)
        return
    assert (job["status"], job["warnings"]) == ("SUCCEEDED", told)
    assert knowledge.document(project, job["document_id"])["versions"][0]["warnings"] == told
    hit = _find(knowledge, project, word)["results"][0]
    assert knowledge.evidence(project, hit["evidence_id"])["page_notes"] == told
    note = add(knowledge, project, "note.md", f"# {word}x")
    assert note["warnings"] == []
    assert knowledge.evidence(project, _find(knowledge, project, f"{word}x")["results"][0]["evidence_id"])["page_notes"] == []


def test_an_upload_is_refused_before_anything_is_stored(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    for name, data, code in (("../x.md", b"a", "KNOWLEDGE_FILE_NAME_INVALID"), ("x.exe", b"a", "KNOWLEDGE_FORMAT_UNSUPPORTED"),
                             ("x.md", b"", "KNOWLEDGE_FILE_EMPTY"), ("x.md", b"PK\x03\x04", "KNOWLEDGE_CONTENT_MISMATCH"),
                             ("x.md", b"a" * (10 * 1024 * 1024 + 1), "KNOWLEDGE_FILE_TOO_LARGE")):
        assert _code(lambda n=name, d=data: start(knowledge, project, n, d)) == code
    assert knowledge.jobs(project) == [] and list(tmp_path.iterdir()) == []


def test_a_transient_failure_is_tried_again_and_then_succeeds(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def flaky(*args: Any) -> Any:
        calls.append(1)
        if len(calls) < 3:
            raise KnowledgeError("KNOWLEDGE_PARSE_TIMEOUT")
        return real_extract(*args)

    monkeypatch.setattr(service_module, "extract", flaky)
    job = add(service(engine, tmp_path), new_project(engine), "a.md", f"x {uuid4()}")
    assert (job["status"], job["attempts"]) == ("SUCCEEDED", 3)


def test_a_failed_import_can_be_retried_or_cancelled_by_a_person(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any) -> Any:
        raise KnowledgeError("KNOWLEDGE_PARSE_TIMEOUT")

    knowledge, project = service(engine, tmp_path), new_project(engine)
    monkeypatch.setattr(service_module, "extract", fail)
    failed, other = (add(knowledge, project, f"{n}.md", f"{n} {uuid4()}") for n in "ab")
    assert (failed["status"], failed["attempts"], failed["retryable"]) == ("FAILED", 3, True)
    monkeypatch.setattr(service_module, "extract", real_extract)
    knowledge.retry(project, failed["id"])
    knowledge.close()
    assert knowledge.job(project, failed["id"])["status"] == "SUCCEEDED"
    assert knowledge.cancel(project, other["id"])["status"] == "CANCELLED"
    assert _code(lambda: knowledge.retry(project, other["id"])) == "KNOWLEDGE_JOB_NOT_RETRYABLE"
    assert _code(lambda: knowledge.cancel(project, failed["id"])) == "KNOWLEDGE_JOB_NOT_CANCELLABLE"
    assert list(tmp_path.iterdir()) == []


def test_a_running_import_can_be_cancelled_and_stores_nothing(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reading, cancelled, pages = threading.Event(), threading.Event(), []

    def slow(item: Any, data: bytes, ocr: OcrSettings, look: Any) -> Any:
        for page in range(3):
            look(page, 3)
            pages.append(page)
            reading.set()
            assert cancelled.wait(30)
        return real_extract(item, data, ocr)

    monkeypatch.setattr(service_module, "extract", slow)
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    job = start(knowledge, project, "a.md", word)
    assert reading.wait(30)
    seen = knowledge.job(project, job["id"])
    assert (seen["status"], seen["stage"], seen["progress"]) == ("RUNNING", "READING", {"done": 0, "total": 3})
    assert knowledge.cancel(project, job["id"])["status"] == "CANCELLED"
    cancelled.set()
    knowledge.close()
    seen = knowledge.job(project, job["id"])
    assert (seen["status"], seen["outcome"], seen["error_code"], seen["retryable"]) == ("CANCELLED", None, None, False)
    assert pages == [0] and _find(knowledge, project, word)["results"] == [] and list(tmp_path.iterdir()) == []


def test_a_cancelled_indexing_keeps_the_document_that_is_stored(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"

    class Cancelling(WordEmbedder):
        def embed(self, texts: Any) -> Any:
            [job] = knowledge.jobs(project)
            knowledge.cancel(project, job["id"])
            return super().embed(texts)

    knowledge._embedder = Cancelling()
    job = add(knowledge, project, "a.md", word)
    assert (job["status"], job["outcome"]) == ("CANCELLED", "NEW_DOCUMENT")
    knowledge._embedder = WordEmbedder("ENGINE_NOT_INSTALLED")
    assert _find(knowledge, project, word)["results"] and list(tmp_path.iterdir()) == []


def test_a_job_whose_process_ended_is_interrupted_and_can_be_retried(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    job = add(knowledge, project, "a.md", f"x {uuid4()}")
    with engine.begin() as connection:
        connection.execute(text("UPDATE corpus_knowledge_jobs SET status = 'RUNNING', stage = 'EMBEDDING', "
                                "heartbeat_at = now() - interval '1 hour' WHERE id = :i"), {"i": UUID(job["id"])})
    seen = knowledge.job(project, job["id"])
    assert (seen["status"], seen["error_code"], seen["retryable"]) == ("FAILED", "KNOWLEDGE_INTERRUPTED", True)
    knowledge.retry(project, job["id"])  # the document is stored, so only the embedding is left to finish
    knowledge.close()
    assert knowledge.job(project, job["id"])["status"] == "SUCCEEDED"


def test_reindex_is_idempotent_and_continues_where_it_stopped(engine: Engine, tmp_path: Path) -> None:
    embedder = WordEmbedder("ENGINE_NOT_INSTALLED")
    knowledge, project = service(engine, tmp_path, embedder), new_project(engine)
    body = "\n\n".join(f"# Part {n}\n\n{uuid4()}" for n in range(70))
    job = add(knowledge, project, "a.md", body)
    assert job["status"] == "SUCCEEDED" and job["warnings"] == ["EMBEDDING_UNAVAILABLE:ENGINE_NOT_INSTALLED"]
    found = _find(knowledge, project, "part")
    assert (found["mode"], found["semantic_unavailable"]) == ("KEYWORD", "ENGINE_NOT_INSTALLED")
    evidence = {hit["evidence_id"] for hit in found["results"]}
    embedder.reason = None
    with engine.begin() as connection:  # as if a run had stopped after its first batch
        connection.execute(text("UPDATE corpus_project_document_versions SET embedded_model = :m, embedded_chunks = 32 "
                                "WHERE project_id = :p"), {"m": embedder.model, "p": UUID(project)})
    for expected in (38, 0):
        before = embedder.texts
        done = knowledge.reindex(project, None, actor="tester")
        knowledge.close()
        assert knowledge.job(project, done["id"])["outcome"] == "REINDEXED"
        assert embedder.texts - before == expected
    found = _find(knowledge, project, "part")
    assert {hit["evidence_id"] for hit in found["results"]} & evidence
    assert found["reranker"] == {"mode": "SHADOW", "applied": False}


class ShortEmbedder(WordEmbedder):
    """Another model with vectors of another length. It breaks after ``limit`` texts."""

    model, limit = "test-short", 10_000

    def embed(self, texts: Any) -> list[tuple[float, ...]]:
        if self.texts >= self.limit:
            raise ToolError("LOCAL_MODEL_TIMEOUT")
        return [vector[:8] for vector in super().embed(texts)]


def test_a_new_model_never_mixes_with_the_vectors_of_the_old_one(engine: Engine, tmp_path: Path) -> None:
    old, project = service(engine, tmp_path, WordEmbedder()), new_project(engine)
    word = f"w{uuid4().hex}"
    add(old, project, "a.md", "\n\n".join(f"# Part {n}\n\n{word} {uuid4()}" for n in range(70)))
    assert old.status(project)["embedding"]["index"] == {"passages": 70, "indexed": 70, "other_model": 0}
    embedder = ShortEmbedder()
    new = service(engine, tmp_path, embedder)
    assert new.status(project)["embedding"]["index"] == {"passages": 70, "indexed": 0, "other_model": 70}
    before = _find(new, project, word)
    assert before["results"] and all(hit["similarity"] is None for hit in before["results"])  # keywords only, no error
    embedder.limit = embedder.texts + 32
    broken = new.reindex(project, None, actor="tester")
    new.close()
    assert new.job(project, broken["id"])["status"] == "FAILED"
    assert new.status(project)["embedding"]["index"] == {"passages": 70, "indexed": 32, "other_model": 0}
    spent, embedder.limit = embedder.texts, 10_000
    done = new.reindex(project, None, actor="tester")
    new.close()
    assert new.job(project, done["id"])["outcome"] == "REINDEXED" and embedder.texts - spent == 38
    assert _find(new, project, word)["results"][0]["similarity"] is not None
    sizes = {row[0]: row[1] for row in engine.connect().execute(text(
        "SELECT e.model, max(vector_dims(e.embedding)) FROM corpus_chunk_embeddings e JOIN corpus_chunks c ON c.id = e.chunk_id "
        "JOIN corpus_project_document_versions m ON m.document_version_id = c.document_version_id "
        "WHERE m.project_id = :p GROUP BY e.model"), {"p": UUID(project)})}
    assert sizes == {"test-words": 64, "test-short": 8}


class OneTextEndsIt(WordEmbedder):
    """What the pinned embedder does with a text that ends its worker each time."""

    def embed(self, texts: Any) -> list[tuple[float, ...]]:
        if any("poison" in value for value in texts):
            raise ToolError(TEXT_REFUSED)
        return super().embed(texts)


def test_a_passage_that_ends_the_model_is_skipped_and_said_and_the_others_are_read(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path, OneTextEndsIt()), new_project(engine), f"w{uuid4().hex}"
    parts = [f"# Part {n}\n\n{word} {'poison' if n == 5 else 'plain'} {uuid4()}" for n in range(70)]
    job = add(knowledge, project, "a.md", "\n\n".join(parts))
    assert job["status"] == "SUCCEEDED" and job["warnings"] == ["PASSAGES_BY_WORDS_ONLY"]
    assert knowledge.status(project)["embedding"]["index"] == {"passages": 70, "indexed": 70, "other_model": 0}
    stored = engine.connect().execute(text(
        "SELECT count(*) FROM corpus_chunk_embeddings e JOIN corpus_chunks c ON c.id = e.chunk_id "
        "JOIN corpus_project_document_versions m ON m.document_version_id = c.document_version_id WHERE m.project_id = :p"),
        {"p": UUID(project)}).scalar_one()
    assert stored == 69 and "poison" in str(_find(knowledge, project, "poison")["results"][0])


def test_a_model_that_fails_during_a_search_leaves_the_keywords(engine: Engine, tmp_path: Path) -> None:
    embedder, word = ShortEmbedder(), f"w{uuid4().hex}"
    knowledge, project = service(engine, tmp_path, embedder), new_project(engine)
    add(knowledge, project, "a.md", f"The {word} is here.")
    embedder.limit = 0
    found = _find(knowledge, project, word)
    assert (found["mode"], found["semantic_unavailable"], len(found["results"])) == ("KEYWORD", "LOCAL_MODEL_TIMEOUT", 1)


def test_metadata_belongs_to_the_project_and_archived_documents_leave_search(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    document = add(knowledge, project, "a.md", word)["document_id"]
    changed = knowledge.update_metadata(project, document, title="Mine", tags=["x", " x ", "y"], notes="n",
                                        archived=False, actor="tester")
    assert (changed["title"], changed["tags"], changed["notes"]) == ("Mine", ["x", "y"], "n")
    assert _find(knowledge, project, word)["results"][0]["title"] == "Mine"
    knowledge.update_metadata(project, document, title=None, tags=[], notes="", archived=True, actor="tester")
    assert _find(knowledge, project, word)["results"] == []
    assert knowledge.list_documents(project, archived=True, limit=10, offset=0)["total"] == 1
    assert _code(lambda: knowledge.update_metadata(project, document, title="x" * 501, tags=[], notes="",
                                                   archived=False, actor="t")) == "KNOWLEDGE_REQUEST_INVALID"


def test_titles_are_found_in_the_named_projects_only_and_as_the_person_named_them(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, other = service(engine, tmp_path), new_project(engine), new_project(engine)
    mark = uuid4().hex
    mine = add(knowledge, project, "a.md", f"one {mark}")["document_id"]
    foreign = add(knowledge, other, "b.md", f"two {mark}")["document_id"]
    for owner, document in ((project, mine), (other, foreign)):
        knowledge.update_metadata(owner, document, title=f"手冊（第二版）100% {mark}", tags=[], notes="", archived=False,
                                  actor="tester")
    words = ["%手冊（第二版）%", f"%{mark}%"]
    found = knowledge.find_titles([project], words, 10)
    assert [(row["id"], row["project_id"]) for row in found] == [(mine, project)]
    assert found[0]["title"].startswith("手冊（第二版）")
    assert {row["id"] for row in knowledge.find_titles([project, other], words, 10)} == {mine, foreign}
    assert knowledge.find_titles([project], [r"%100\%%", "%one%"], 10) == []  # the content is not searched
    assert knowledge.find_titles([], words, 10) == []


def test_search_finds_chinese_by_character_pairs_and_treats_wildcards_as_text(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    add(knowledge, project, "zh.md", f"本研究比較專案知識管理的方法 {uuid4()}")
    assert _find(knowledge, project, "知識管理")["results"][0]["keyword_score"] > 0
    assert _code(lambda: _find(knowledge, project, " % _ ")) == "KNOWLEDGE_QUERY_EMPTY"


def test_the_end_of_a_long_question_finds_its_passage(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path, WordEmbedder("ENGINE_NOT_INSTALLED")), new_project(engine)
    add(knowledge, project, "pump.md", f"離心泵的潤滑油更換週期是三個月 {uuid4()}")
    add(knowledge, project, "other.md", f"供應商名單與倉庫表單 {uuid4()}")
    question = "我們公司去年換了供應商，倉庫的同事一直在抱怨流程太複雜而且要填的表單很多，另外想請教一下潤滑油更換週期"
    found = _find(knowledge, project, question)
    assert "pump.md" in {item["file_name"] for item in found["results"]} and not found["question_limited"]
    longer = _find(knowledge, project, " ".join(f"filler{number}" for number in range(900)) + " 潤滑油更換週期")
    assert [item["file_name"] for item in longer["results"]] == ["pump.md"] and longer["question_limited"]


def test_the_best_passage_survives_the_candidate_limit(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search_module, "MAX_CANDIDATES", 3)
    knowledge, project = service(engine, tmp_path, WordEmbedder("ENGINE_NOT_INSTALLED")), new_project(engine)
    for number in range(12):
        add(knowledge, project, f"n{number}.md", f"The gasket is mentioned once among other words {uuid4()}")
    add(knowledge, project, "best.md", f"Gasket torque: tighten the gasket, then check the gasket {uuid4()}")
    for query in ("gasket", "gasket torque"):
        found = _find(knowledge, project, query)
        assert found["results"][0]["file_name"] == "best.md" and found["candidates_truncated"], query


def test_a_search_can_be_narrowed_to_documents_of_the_project_only(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, other = service(engine, tmp_path), new_project(engine), new_project(engine)
    mine = [add(knowledge, project, f"{name}.md", f"gasket {name} {uuid4()}")["document_id"] for name in ("a", "b")]
    foreign = add(knowledge, other, "c.md", f"gasket c {uuid4()}")["document_id"]
    found = knowledge.search(project, "gasket", ceiling=LEVEL.RESTRICTED, limit=10, document_ids=[mine[1], foreign])
    assert [item["document_id"] for item in found["results"]] == [mine[1]]
    assert not knowledge.search(project, "gasket", ceiling=LEVEL.RESTRICTED, limit=10, document_ids=[foreign])["results"]


def test_a_persons_relationship_is_confirmed_and_needs_visible_evidence(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    word = f"w{uuid4().hex}"
    left, right, third = (UUID(add(knowledge, project, f"{n}.md", f"{n} {word}{n}")["document_id"]) for n in "abc")
    evidence = {hit["document_id"]: UUID(hit["evidence_id"]) for n in "abc"
                for hit in _find(knowledge, project, f"{word}{n}")["results"]}
    item = NewRelationship(left, right, RelationshipType.SUPPORTS, (evidence[str(left)],), "because")
    made = knowledge.relate(project, item, actor="tester")
    assert (made["status"], made["origin"], made["decided_by"]) == ("CONFIRMED", "PERSON", "tester")
    assert made["evidence"] == [{"evidence_id": str(evidence[str(left)]), "document_id": str(left)}]
    assert _code(lambda: knowledge.relate(project, item, actor="t")) == "KNOWLEDGE_RELATIONSHIP_EXISTS"
    foreign = NewRelationship(left, right, RelationshipType.RELATED, (evidence[str(third)],))
    assert _code(lambda: knowledge.relate(project, foreign, actor="t")) == "KNOWLEDGE_NOT_FOUND"
    knowledge.relate(project, NewRelationship(right, left, RelationshipType.RELATED), actor="t")
    mirrored = NewRelationship(left, right, RelationshipType.RELATED)
    assert _code(lambda: knowledge.relate(project, mirrored, actor="t")) == "KNOWLEDGE_RELATIONSHIP_EXISTS"
    knowledge.delete_relationship(project, made["id"])
    assert _code(lambda: knowledge.delete_relationship(project, made["id"])) == "KNOWLEDGE_NOT_FOUND"
    assert len(knowledge.relationships(project, str(left))) == 1 and knowledge.relationships(project, str(third)) == []


def test_signals_only_propose_and_a_decision_is_final(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, doi = service(engine, tmp_path), new_project(engine), f"10.1234/{uuid4().hex}"
    shared = f"identical {uuid4()}"
    names = {"paper.md": f"# Paper\n\nDOI: {doi}", "copy.txt": f"Preprint\n\nhttps://doi.org/{doi} draft",
             "citing.md": f"# Survey\n\nWe extend https://doi.org/{doi} here.",
             "same.txt": shared, "same.md": shared + "\n"}
    ids = {name: add(knowledge, project, name, body)["document_id"] for name, body in names.items()}
    assert knowledge.propose_relationships(project, actor="tester") >= 4
    rows = knowledge.relationships(project, None)
    assert all((row["status"], row["origin"], row["decided_by"]) == ("PROPOSED", "DETERMINISTIC", None) for row in rows)
    assert all(row["evidence"] for row in rows)
    pairs = {(row["type"], frozenset((row["left"]["id"], row["right"]["id"]))): row for row in rows}
    same = pairs["SAME_WORK", frozenset((ids["paper.md"], ids["copy.txt"]))]
    twin = pairs["DUPLICATE_OF", frozenset((ids["same.txt"], ids["same.md"]))]
    cites = pairs["CITES", frozenset((ids["citing.md"], ids["paper.md"]))]
    assert cites["left"]["id"] == ids["citing.md"] and cites["signal"] == "CITATION"
    assert doi in knowledge.evidence(project, cites["evidence"][0]["evidence_id"])["quote"]
    assert knowledge.decide_relationship(project, same["id"], confirm=True, actor="p")["status"] == "CONFIRMED"
    assert knowledge.decide_relationship(project, same["id"], confirm=True, actor="q")["decided_by"] == "p"
    assert knowledge.decide_relationship(project, twin["id"], confirm=False, actor="p")["status"] == "REJECTED"
    assert _code(lambda: knowledge.decide_relationship(project, twin["id"], confirm=True, actor="p")
                 ) == "KNOWLEDGE_RELATIONSHIP_DECIDED"
    assert knowledge.propose_relationships(project, actor="tester") == 0  # a rejected signal does not ask again


def test_removal_needs_the_current_preview_and_purges_unused_content(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), f"w{uuid4().hex}"
    original = tmp_path.parent / f"{word}.md"
    original.write_text(word, encoding="utf-8")
    document = add(knowledge, project, original.name, original.read_bytes())["document_id"]
    evidence = _find(knowledge, project, word)["results"][0]["evidence_id"]
    digest = knowledge.document(project, document)["versions"][0]["content_hash"]
    stale = knowledge.removal_preview(project, document)
    assert (stale["removes"]["versions"], stale["original_file"]) == (1, "NOT_TOUCHED")
    knowledge.update_metadata(project, document, title="t", tags=[], notes="", archived=False, actor="t")
    assert _code(lambda: knowledge.remove(project, document, confirmation=stale["confirmation"], actor="t")
                 ) == "KNOWLEDGE_PREVIEW_STALE"
    fresh = knowledge.removal_preview(project, document)["confirmation"]
    assert knowledge.remove(project, document, confirmation=fresh, actor="t")["status"] == "REMOVED"
    assert _code(lambda: knowledge.evidence(project, evidence)) == "KNOWLEDGE_NOT_FOUND"
    assert _one(engine, "SELECT count(*) FROM corpus_document_versions WHERE content_hash = :h", h=digest) == 0
    assert _one(engine, "SELECT reason FROM corpus_purge_tombstones WHERE content_hash = :h",
                h=digest) == "NO_PROJECT_ASSOCIATION_LEFT"
    assert original.read_text(encoding="utf-8") == word  # the person's own file is untouched
    assert add(knowledge, project, "again.md", word)["status"] == "SUCCEEDED"


def test_a_document_with_a_running_job_is_not_removed(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    job = add(knowledge, project, "a.md", f"x {uuid4()}")
    with engine.begin() as connection:
        connection.execute(text("UPDATE corpus_knowledge_jobs SET status = 'RUNNING' WHERE id = :i"),
                           {"i": UUID(job["id"])})
    preview = knowledge.removal_preview(project, job["document_id"])
    assert _code(lambda: knowledge.remove(project, job["document_id"], confirmation=preview["confirmation"], actor="t")
                 ) == "KNOWLEDGE_DOCUMENT_BUSY"


def test_a_configured_scanner_that_cannot_run_blocks_the_import(engine: Engine, tmp_path: Path) -> None:
    missing = f"clamav:{(tmp_path / 'no-such-scanner.exe').as_posix()}"
    knowledge = service(engine, tmp_path / "staging", knowledge_malware_scanner=missing)
    job = add(knowledge, new_project(engine), "a.md", f"x {uuid4()}")
    assert (job["status"], job["error_code"]) == ("FAILED", "KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE")


def test_ocr_is_only_configured_when_the_named_program_exists() -> None:
    assert OcrSettings().state == "OCR_ENGINE_NOT_INSTALLED"
    assert OcrSettings("C:/no/tesseract.exe" if sys.platform == "win32" else "/no/tesseract").state == (
        "OCR_ENGINE_NOT_INSTALLED")


def test_a_question_nothing_relates_to_finds_nothing(engine: Engine, tmp_path: Path) -> None:
    embedder = WordEmbedder()
    knowledge, project = service(engine, tmp_path, embedder), new_project(engine)
    add(knowledge, project, "a.md", "alpha beta gamma")
    embedder.minimum_similarity = 0.9
    answer = _find(knowledge, project, "unrelated")
    assert (answer["results"], answer["mode"]) == ([], "HYBRID")
    assert _find(knowledge, project, "alpha beta gamma")["results"][0]["similarity"] > 0.9


def test_removal_also_deletes_the_staged_copy_of_an_import_that_stopped_after_storing(
        engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    job = add(knowledge, project, "a.md", f"x {uuid4()}")
    copy = tmp_path / job["id"]  # what an interruption during the embedding leaves behind
    copy.mkdir()
    (copy / "source").write_bytes(b"x")
    preview = knowledge.removal_preview(project, job["document_id"])
    knowledge.remove(project, job["document_id"], confirmation=preview["confirmation"], actor="t")
    assert not copy.exists()


def test_the_purge_takes_the_file_name_an_operator_import_recorded(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, name = service(engine, tmp_path), new_project(engine), f"{uuid4()}.pdf"
    document = add(knowledge, project, "a.md", f"x {uuid4()}")["document_id"]
    with engine.begin() as connection:
        connection.execute(text("WITH s AS (INSERT INTO corpus_sources(id, source_type, registered_root, relative_path, "
                                "status) VALUES (gen_random_uuid(), 'LOCAL_APPROVED_ROOT', '/r', :n, 'REGISTERED') "
                                "RETURNING id) UPDATE corpus_documents SET source_id = (SELECT id FROM s) WHERE id = "
                                "(SELECT document_id FROM corpus_project_documents WHERE id = :d)"),
                           {"n": name, "d": UUID(document)})
    preview = knowledge.removal_preview(project, document)
    knowledge.remove(project, document, confirmation=preview["confirmation"], actor="t")
    assert _one(engine, "SELECT count(*) FROM corpus_sources WHERE relative_path = :n", n=name) == 0


def test_failed_imports_that_keep_their_copy_share_one_limit_and_cancelling_frees_it(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without it, each upload that needs OCR on a computer without OCR would stay on the disk for ever."""
    def fail(*_: Any) -> Any:
        raise KnowledgeError("OCR_ENGINE_NOT_INSTALLED")

    monkeypatch.setattr(service_module, "extract", fail)
    knowledge, project, other = service(engine, tmp_path), new_project(engine), new_project(engine)
    held = _one(engine, "SELECT coalesce(sum(file_size), 0) FROM corpus_knowledge_jobs WHERE kind = 'IMPORT' AND "
                        "(status IN ('QUEUED', 'RUNNING') OR (status = 'FAILED' AND retryable))")
    kept = add(knowledge, project, "a.md", f"x {uuid4()}")
    monkeypatch.setattr(service_module.jobs, "MAX_STAGED_BYTES", int(held) + 60)
    copies = len(list(tmp_path.iterdir()))
    assert _code(lambda: add(knowledge, other, "b.md", f"y {uuid4()}")) == "KNOWLEDGE_STAGING_FULL"
    assert len(list(tmp_path.iterdir())) == copies == 1
    knowledge.cancel(project, kept["id"])
    assert add(knowledge, other, "b.md", f"y {uuid4()}")["error_code"] == "OCR_ENGINE_NOT_INSTALLED"


_KILLED = """
import os, sys
from pathlib import Path
from sqlalchemy import create_engine
from tests.integration.project_knowledge_support import service, start
knowledge = service(create_engine(os.environ["PADOS_RC2_D4_TEST_DATABASE_URL"]), Path(sys.argv[1]))
knowledge._enqueue = lambda *_: os._exit(7)
start(knowledge, sys.argv[2], "secret.md", "a confidential text")
"""


def _killed_upload(folder: Path, project: str) -> None:
    done = subprocess.run([sys.executable, "-c", _KILLED, str(folder), project], check=False, timeout=120)
    assert done.returncode == 7
    assert [path for path in folder.rglob("source") if b"confidential" in path.read_bytes()]


@pytest.mark.parametrize("next_step", ["look", "import"])
def test_the_copy_of_an_upload_that_was_killed_is_removed(engine: Engine, tmp_path: Path, next_step: str) -> None:
    project = new_project(engine)
    _killed_upload(tmp_path, project)
    knowledge = service(engine, tmp_path)
    if next_step == "look":
        knowledge.jobs(project)
    else:
        add(knowledge, project, "b.md", f"y {uuid4()}")
    assert list(tmp_path.iterdir()) == []


def test_cleaning_up_takes_no_running_upload_no_copy_of_a_job_and_nothing_unknown(
        engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any) -> Any:
        raise KnowledgeError("OCR_ENGINE_NOT_INSTALLED")

    monkeypatch.setattr(service_module, "extract", fail)
    knowledge, other, project = service(engine, tmp_path), service(engine, tmp_path), new_project(engine)
    kept = add(knowledge, project, "a.md", f"x {uuid4()}")
    assert kept["retryable"] is True
    unknown = [tmp_path / str(uuid4()) / "source", tmp_path / "notes" / "mine.txt"]
    for path in unknown:
        path.parent.mkdir()
        path.write_text("not known to this installation", encoding="utf-8")

    async def slowly() -> Any:
        yield b"first part, "
        await asyncio.to_thread(other.jobs, project)  # another program of PADOS cleans up in the middle
        yield b"second part"

    running = asyncio.run(knowledge.start_import(project, ImportRequest("b.md", "tester"), slowly()))
    knowledge.close()
    other.jobs(project)
    assert {path.name for path in tmp_path.iterdir()} == {kept["id"], running["id"], *(path.parent.name for path in unknown)}
    assert (tmp_path / running["id"] / "source").read_bytes() == b"first part, second part"
    assert all(path.is_file() for path in unknown)


def test_an_upload_for_another_database_is_left_alone(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = new_project(engine)
    _killed_upload(tmp_path, project)
    before = sorted(path.name for path in tmp_path.iterdir())
    knowledge = service(engine, tmp_path)
    monkeypatch.setattr(knowledge, "_owner", lambda: "0" * 64)
    knowledge.jobs(project)
    assert sorted(path.name for path in tmp_path.iterdir()) == before


def test_two_projects_that_end_their_uploads_together_share_one_limit(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    one, two = UUID(new_project(engine)), UUID(new_project(engine))
    held = _one(engine, "SELECT coalesce(sum(file_size), 0) FROM corpus_knowledge_jobs WHERE kind = 'IMPORT' AND "
                        "(status IN ('QUEUED', 'RUNNING') OR (status = 'FAILED' AND retryable))")
    monkeypatch.setattr(job_rows, "MAX_STAGED_BYTES", int(held) + 100)
    job = job_rows.NewJob("IMPORT", "tester", file_name="a.md", file_size=60, content_hash="0" * 64,
                          classification=LEVEL.INTERNAL)
    second: list[str] = []

    def other() -> None:
        with Session(engine) as session:
            try:
                job_rows.insert(session, two, job)
                session.commit()
                second.append("STORED")
            except KnowledgeError as exc:
                second.append(exc.code)

    with Session(engine) as session:
        job_rows.insert(session, one, job)
        thread = threading.Thread(target=other, daemon=True)
        thread.start()
        thread.join(1)
        waited = list(second)
        job_rows.insert(session, one, job_rows.NewJob("REINDEX", "tester"))  # the first may go on: no lock the other way round
        session.commit()
    thread.join(20)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM corpus_knowledge_jobs WHERE project_id = ANY(:p)"), {"p": [one, two]})
    assert (waited, second) == ([], ["KNOWLEDGE_STAGING_FULL"])
