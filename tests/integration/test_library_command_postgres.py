# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""``pados knowledge import-folder`` on a real database, and documents of the older import page in the same search."""
from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine
from typer.testing import CliRunner, Result

from pados.cli import knowledge as command
from pados.cli.main import app
from pados.enterprise.classification import DataClassification
from tests.integration.project_knowledge_support import new_project, service
from tests.integration.test_corpus_ingest_postgres import _ingest
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    root = tmp_path / "Papers"
    (root / "sub").mkdir(parents=True)
    (root / ".hidden").mkdir()
    for name, body in (("a.md", "alpha"), ("sub/b.txt", "beta"), ("tool.exe", "x"), (".hidden/c.md", "gamma")):
        (root / name).write_text(f"{body} {root}\n", encoding="utf-8")
    return root


def _command(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *args: str, answer: str | None = None) -> Result:
    monkeypatch.setattr(command, "KnowledgeService", lambda _settings: service(engine, tmp_path / "staging"))
    (tmp_path / "staging").mkdir(exist_ok=True)
    monkeypatch.setattr("tests.integration.project_knowledge_support.KnowledgeService.dispose", lambda _self: None)
    return CliRunner().invoke(app, ["knowledge", "import-folder", *args], input=answer)


def _count(engine: Engine, tmp_path: Path, project: str) -> int:
    return int(service(engine, tmp_path).list_documents(project, archived=False, limit=10, offset=0)["total"])


def _json(result: Result) -> dict[str, Any]:
    return dict(json.loads(result.stdout[result.stdout.index("{"):]))


def test_a_folder_is_imported_and_the_second_time_only_its_changes(engine: Engine, tmp_path: Path, folder: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    project = new_project(engine)
    options = (str(folder), "--project", project, "--yes", "--json")
    first = _json(_command(engine, tmp_path, monkeypatch, *options))
    assert {item["path"]: item["status"] for item in first["results"]} == {"a.md": "SUCCEEDED", "sub/b.txt": "SUCCEEDED"}
    assert first["plan"]["counts"]["REFUSED"] == 1 and ".hidden/c.md" not in str(first)
    (folder / "a.md").write_text("alpha changed\n", encoding="utf-8")
    (folder / "sub" / "b.txt").unlink()
    second = _json(_command(engine, tmp_path, monkeypatch, *options))
    assert [item["path"] for item in second["results"]] == ["a.md"]
    assert [item["path"] for item in second["plan"]["gone"]] == ["sub/b.txt"]
    assert _count(engine, tmp_path, project) == 2  # nothing was deleted, and the change is a version


def test_nothing_is_imported_without_an_answer(engine: Engine, tmp_path: Path, folder: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    project = new_project(engine)
    result = _command(engine, tmp_path, monkeypatch, str(folder), "--project", project, answer="n\n")
    assert result.exit_code == 0 and "tool.exe: KNOWLEDGE_FORMAT_UNSUPPORTED" in result.output
    assert _count(engine, tmp_path, project) == 0


def test_a_missing_folder_or_project_is_refused(engine: Engine, tmp_path: Path, folder: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    missing = _command(engine, tmp_path, monkeypatch, str(folder / "no"), "--project", new_project(engine), "--yes")
    assert missing.exit_code == 1 and "FOLDER_NOT_FOUND" in missing.output
    unknown = _command(engine, tmp_path, monkeypatch, str(folder), "--project", str(uuid4()), "--yes")
    assert unknown.exit_code == 1 and "KNOWLEDGE_PROJECT_NOT_FOUND" in unknown.output


def test_a_link_out_of_the_folder_is_not_followed(tmp_path: Path, folder: Path) -> None:
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "secret.md").write_text("secret", encoding="utf-8")
    try:
        os.symlink(outside, folder / "link", target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi  # noqa: PLC0415 - a junction needs no privilege, a symbolic link on Windows does

        _winapi.CreateJunction(str(outside), str(folder / "link"))
    assert set(command.found_files(folder)) == {"a.md", "sub/b.txt", "tool.exe"}


def test_a_file_that_changes_after_the_preview_is_not_imported(engine: Engine, tmp_path: Path, folder: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    project, real = new_project(engine), command._blocks

    async def written_meanwhile(path: Path) -> AsyncIterator[bytes]:
        async for block in real(path):
            yield block
        if path.name == "a.md":
            yield b"a line that another program appended"

    options = (str(folder), "--project", project, "--yes", "--json")
    with monkeypatch.context() as patch:
        patch.setattr(command, "_blocks", written_meanwhile)
        result = _command(engine, tmp_path, monkeypatch, *options)
    assert result.exit_code == 1
    assert {item["path"]: item["error"] for item in _json(result)["results"]} == {
        "a.md": "KNOWLEDGE_FILE_CHANGED", "sub/b.txt": None}
    assert _count(engine, tmp_path, project) == 1 and list((tmp_path / "staging").iterdir()) == []
    again = _json(_command(engine, tmp_path, monkeypatch, *options))
    assert [(item["path"], item["status"]) for item in again["results"]] == [("a.md", "SUCCEEDED")]


@pytest.mark.parametrize(("choice", "level", "imported"), [("refuse", "INTERNAL", False), ("keep", "INTERNAL", True),
                                                          ("raise", "RESTRICTED", True)])
def test_a_stricter_level_for_changed_files_is_decided_by_the_person(engine: Engine, tmp_path: Path, folder: Path,
                                                                    monkeypatch: pytest.MonkeyPatch, choice: str,
                                                                    level: str, imported: bool) -> None:
    project = new_project(engine)
    options = (str(folder), "--project", project, "--yes", "--json")
    _command(engine, tmp_path, monkeypatch, *options)
    (folder / "a.md").write_text(f"changed {folder}", encoding="utf-8")
    (folder / "new.md").write_text(f"new {folder}", encoding="utf-8")
    result = _command(engine, tmp_path, monkeypatch, *options, "--level", "RESTRICTED", "--lower-documents", choice)
    errors = {item["path"]: item["error"] for item in _json(result)["results"]}
    assert errors == {"a.md": None if imported else "KNOWLEDGE_CLASSIFICATION_CONFLICT", "new.md": None}
    assert result.exit_code == (0 if imported else 1)
    found = service(engine, tmp_path).list_documents(project, archived=False, limit=10, offset=0)["documents"]
    levels = {item["title"]: (item["classification"], item["version_count"]) for item in found}
    assert levels["a"] == (level, 2 if imported else 1) and levels["new"] == ("RESTRICTED", 1)
    assert levels["b"] == ("INTERNAL", 1)


def test_what_the_older_page_imported_is_found_by_the_same_search(engine: Engine, tmp_path: Path) -> None:
    project, word = new_project(engine), f"quokka{uuid4().hex[:8]}"
    _ingest(engine, tmp_path / "old", project, {"old.pdf": f"The {word} sentence."})
    knowledge = service(engine, tmp_path)
    found = knowledge.search(project, word, ceiling=DataClassification.RESTRICTED, limit=5)["results"]
    assert any(word in hit["quote"] for hit in found)
