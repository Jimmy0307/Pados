"""One staged PDF of a batch: only for a caller that the control plane lets read, only the project's own, only unchanged."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from pados.config import Settings
from pados.corpus import operator
from pados.corpus.api import register_corpus_routes

PROJECT = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
PDF = b"%PDF-1.4 synthetic"


def _refuse() -> None:
    raise HTTPException(status_code=403, detail="CONTROL_TOKEN_REQUIRED")


@pytest.fixture
def batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    config = SimpleNamespace(staging_root=(tmp_path / "staging").resolve(), artifact_root=tmp_path / "artifacts",
                             max_documents=100, max_file_bytes=1024, corpus_database="synthetic")
    monkeypatch.setattr(operator, "configuration", lambda: config)
    batch_id = "33333333-3333-4333-8333-333333333333"
    root = config.staging_root / PROJECT / batch_id
    root.mkdir(parents=True)
    (root / "paper.pdf").write_bytes(PDF)
    (root / "unrecorded.pdf").write_bytes(PDF)
    manifest = {"project_id": PROJECT, "batch_id": batch_id, "database_target": "synthetic", "approved_root": str(root),
                "files": [{"relative_path": "paper.pdf", "sha256": operator._sha256_bytes(PDF)},
                          {"relative_path": "../../../outside.pdf", "sha256": operator._sha256_bytes(PDF)}]}
    path = config.artifact_root / "batches" / f"{batch_id}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "outside.pdf").write_bytes(PDF)
    return batch_id, root


def _client(auth: object = lambda: None) -> TestClient:
    app = FastAPI()
    register_corpus_routes(app, Settings(), content_auth=Depends(auth))
    return TestClient(app)


def _get(client: TestClient, batch_id: str, path: str = "paper.pdf", project: str = PROJECT) -> tuple[int, object]:
    answer = client.get(f"/api/corpus/batches/{batch_id}/file", params={"project_id": project, "path": path})
    return answer.status_code, answer.content if answer.status_code == 200 else answer.json()["detail"]


def test_the_recorded_file_is_sent_as_a_download(batch: tuple[str, Path]) -> None:
    answer = _client().get(f"/api/corpus/batches/{batch[0]}/file", params={"project_id": PROJECT, "path": "paper.pdf"})
    assert answer.status_code == 200 and answer.content == PDF
    assert answer.headers["content-type"] == "application/pdf"
    assert answer.headers["content-disposition"].startswith("attachment;")
    assert answer.headers["x-pados-sha256"] == operator._sha256_bytes(PDF)


def test_everything_else_is_refused(batch: tuple[str, Path]) -> None:
    batch_id, root = batch
    client = _client()
    assert _get(_client(_refuse), batch_id) == (403, "CONTROL_TOKEN_REQUIRED")
    for path, project, status, code in (
            ("paper.pdf", OTHER, 404, "BATCH_NOT_FOUND"), ("unrecorded.pdf", PROJECT, 404, "FILE_NOT_FOUND"),
            ("../../../outside.pdf", PROJECT, 409, "FILE_UNAVAILABLE")):
        found = _get(client, batch_id, path, project)
        assert found[0] == status and found[1]["code"] == code  # type: ignore[index]
    (root / "paper.pdf").write_bytes(PDF + b" changed")
    assert _get(client, batch_id)[1]["code"] == "STAGING_TREE_CHANGED"  # type: ignore[index]
    (root / "paper.pdf").unlink()
    assert _get(client, batch_id)[1]["code"] == "FILE_UNAVAILABLE"  # type: ignore[index]
