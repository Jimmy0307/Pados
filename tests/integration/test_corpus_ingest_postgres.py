# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""Corpus ingest: a known document never hides the new ones of its batch, and a transient parse failure publishes
nothing (CORPUS-RETRY).

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database migrated to every head).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pados.corpus import operator, pipeline
from pados.corpus.pdf import ParsedPdf
from pados.corpus.persistence import persist_pilot_result
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture
from tests.unit.test_p2_11_pdf_isolation import text_pdf


def _project(engine: Engine) -> str:
    project_id = str(uuid4())
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects(id, name, root_path) VALUES (CAST(:i AS uuid), :n, :r)"),
                           {"i": project_id, "n": f"corpus-{project_id}", "r": f"/synthetic/{project_id}"})
    return project_id


def _ingest(engine: Engine, root: Path, project_id: str, documents: dict[str, str]) -> tuple[dict[str, Any], str]:
    root.mkdir(parents=True)
    for name, content in documents.items():
        (root / name).write_bytes(text_pdf([content]))
    result = pipeline.run_fixture_pilot(root, project_id=project_id, embedding_policy="KEYWORD_ONLY")
    with Session(engine) as session:
        return result["receipt"], persist_pilot_result(session, result, corpus_root=root, project_id=project_id)


def _statuses(engine: Engine, batch_id: str) -> list[str]:
    with engine.connect() as connection:
        return sorted(connection.execute(text(
            "SELECT extraction_status FROM corpus_document_versions WHERE ingestion_batch_id = CAST(:b AS uuid)"),
            {"b": batch_id}).scalars())


def test_a_known_document_does_not_hide_the_new_one_in_its_batch(engine: Engine, tmp_path: Path) -> None:
    project, known, new = _project(engine), f"known {uuid4()}", f"new {uuid4()}"
    _, first = _ingest(engine, tmp_path / "a", project, {"known.pdf": known})
    receipt, second = _ingest(engine, tmp_path / "b", project, {"known.pdf": known, "new.pdf": new})
    assert second != first and receipt["idempotency"] == "PARTIAL_DUPLICATE_NEW_CONTENT_PUBLISHED"
    assert (receipt["accepted"], receipt["duplicate"], receipt["parsed_pages"]) == (1, 1, 1)
    assert "DUPLICATE" in _statuses(engine, second) and len(_statuses(engine, second)) == 2


def test_a_batch_of_known_documents_stays_idempotent(engine: Engine, tmp_path: Path) -> None:
    project, known = _project(engine), f"known {uuid4()}"
    _, first = _ingest(engine, tmp_path / "a", project, {"known.pdf": known})
    receipt, again = _ingest(engine, tmp_path / "b", project, {"known.pdf": known})
    assert again == first and receipt["idempotency"] == "EXACT_DUPLICATE_EXISTING_VERSION"


def test_another_project_that_holds_the_same_bytes_is_never_revealed(engine: Engine, tmp_path: Path) -> None:
    """The second project gets its own association with the stored version, and the receipt of a new document."""
    known, owner, other = f"known {uuid4()}", _project(engine), _project(engine)
    first_receipt, first = _ingest(engine, tmp_path / "a", owner, {"secret-name.pdf": known})
    receipt, batch = _ingest(engine, tmp_path / "b", other, {"mine.pdf": known})
    volatile = {"batch_id", "project_id", "root"}
    assert {k: v for k, v in receipt.items() if k not in volatile} == {
        k: v for k, v in first_receipt.items() if k not in volatile}
    assert batch not in ("", first) and (receipt["accepted"], receipt["duplicate"]) == (1, 0)
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT m.project_id::text, m.file_name, m.document_version_id FROM corpus_project_document_versions m "
            "WHERE m.project_id::text = ANY(:p)"), {"p": [owner, other]}).all()
    assert {(row[0], row[1]) for row in rows} == {(owner, "secret-name.pdf"), (other, "mine.pdf")}
    assert len({row[2] for row in rows}) == 1  # one canonical version, stored once


def test_a_transient_failure_keeps_the_batch_retryable_for_a_bounded_number_of_attempts(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "busy.pdf").write_bytes(text_pdf(["busy"]))
    (tmp_path / "fine.pdf").write_bytes(text_pdf(["fine"]))
    real = pipeline.parse_pdf

    def parse(path: Path) -> ParsedPdf:
        if path.name == "busy.pdf":
            monkeypatch.setattr("pados.corpus.pdf.run_pdf_parse", _busy)
            try:
                return real(path)
            finally:
                monkeypatch.setattr("pados.corpus.pdf.run_pdf_parse", run)
        return real(path)

    from pados.corpus import pdf as corpus_pdf
    from pados.corpus.pdf_isolation import PdfParseOutcome

    run = corpus_pdf.run_pdf_parse

    def _busy(*_args: object, **_kwargs: object) -> PdfParseOutcome:
        return PdfParseOutcome("PDF_PARSE_BUSY")

    monkeypatch.setattr(pipeline, "parse_pdf", parse)
    manifest: dict[str, Any] = {}
    for _ in range(operator.MAX_TRANSIENT_ATTEMPTS - 1):
        with pytest.raises(operator.OperatorError) as refused:
            operator._defer_transient_failures(manifest, pipeline.run_fixture_pilot(tmp_path))
        assert refused.value.code == "INGEST_TRANSIENT_FAILURE"
    operator._defer_transient_failures(manifest, pipeline.run_fixture_pilot(tmp_path))  # the last attempt publishes
    assert manifest["transient_failures"] == {"busy.pdf": "PDF_PARSE_BUSY"}
    monkeypatch.setattr(pipeline, "parse_pdf", real)
    recovered: dict[str, Any] = {"transient_attempts": 1}
    operator._defer_transient_failures(recovered, pipeline.run_fixture_pilot(tmp_path))
    assert recovered["transient_failures"] == {}
