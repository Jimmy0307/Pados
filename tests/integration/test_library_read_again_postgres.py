# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""A file that an earlier parser read is read again: the rules of a folder, of levels, kept files and the clean-up still hold."""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.folders import ListedFile
from pados.project_knowledge.service import KnowledgeService
from pados.project_knowledge.versions import OldVersions
from tests.integration.project_knowledge_support import add, new_project, service, start
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture

LEVEL = DataClassification
OLD = OldVersions()


def _table() -> str:
    return f"a,b\n{uuid4()},1\n"


def _place(path: str) -> dict[str, str]:
    return {"folder": "F", "path": path}


def _by_an_earlier_parser(engine: Engine, project: str, change: str = "") -> None:
    """Every version of the project as an earlier parser left it; ``change`` makes its text differ from today's."""
    with engine.begin() as connection:
        connection.execute(text(
            f"UPDATE corpus_pages x SET anchor = x.anchor - 'source_record' {change} FROM corpus_project_document_versions m "
            "WHERE m.document_version_id = x.document_version_id AND m.project_id = CAST(:p AS uuid)"), {"p": project})
        connection.execute(text("UPDATE corpus_project_document_versions SET parser_version = 'pados-knowledge-1' "
                                "WHERE project_id = CAST(:p AS uuid)"), {"p": project})


DIFFERENT = ", normalized_text = x.normalized_text || ' 0'"


def _cells(knowledge: KnowledgeService, project: str, document: str, version: int = 1) -> bool:
    return knowledge.exact_version(project, document, version)["source_sha256"] is not None


def _state(knowledge: KnowledgeService, project: str, path: str, body: str) -> dict[str, Any]:
    listed = ListedFile(path, len(body.encode()), hashlib.sha256(body.encode()).hexdigest())
    return dict(knowledge.library.plan_folder(project, "F", [listed])["files"][0])


def _clean_up(knowledge: KnowledgeService, project: str) -> int:
    seen = knowledge.library.old_versions(project, OLD)
    return int(knowledge.library.remove_old_versions(project, OLD, confirmation=seen["confirmation"], actor="tester")["versions"])


@pytest.mark.parametrize("change", ["", DIFFERENT])
@pytest.mark.parametrize("path", ["t.csv", "renamed.csv"])
def test_a_stricter_level_is_a_question_and_a_lower_one_changes_nothing(engine: Engine, tmp_path: Path, path: str,
                                                                        change: str) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), _table()
    document = add(knowledge, project, "t.csv", body, classification=LEVEL.CONFIDENTIAL, **_place("t.csv"))["document_id"]
    _by_an_earlier_parser(engine, project, change)
    try:
        code = add(knowledge, project, path, body, classification=LEVEL.RESTRICTED, **_place(path))["error_code"]
    except KnowledgeError as refused:
        code = refused.code
    assert code == "KNOWLEDGE_CLASSIFICATION_CONFLICT"
    assert knowledge.document(project, document)["version_count"] == 1 and not _cells(knowledge, project, document)
    assert _state(knowledge, project, "t.csv", body)["state"] == "UNCHANGED"

    again = add(knowledge, project, path, body, classification=LEVEL.INTERNAL, **_place(path))
    outcome, version = ("NEW_VERSION", 2) if change else ("READ_AGAIN", 1)
    assert (again["status"], again["outcome"], again["document_id"]) == ("SUCCEEDED", outcome, document)
    now = knowledge.document(project, document)
    assert (now["classification"], now["version_count"]) == ("CONFIDENTIAL", version)
    assert _cells(knowledge, project, document, version)
    assert _state(knowledge, project, path, body)["state"] == "UNCHANGED", "the file of the folder is this document"


def test_a_stricter_level_without_a_folder_is_not_dropped_either(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), _table()
    document = add(knowledge, project, "t.csv", body)["document_id"]
    _by_an_earlier_parser(engine, project)
    assert add(knowledge, project, "t.csv", body, classification=LEVEL.RESTRICTED)["error_code"] == "KNOWLEDGE_CLASSIFICATION_CONFLICT"
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_FILE_CHANGED"):
        start(knowledge, project, "t.csv", body, sha256="0" * 64)  # the digest of the preview counts here too
    knowledge.classify(project, document, LEVEL.RESTRICTED, actor="tester", may_lower=False)
    assert add(knowledge, project, "t.csv", body, classification=LEVEL.RESTRICTED)["outcome"] == "READ_AGAIN"


def test_bytes_of_one_document_do_not_become_a_version_of_another(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), _table()
    holder, other = (add(knowledge, project, f"{name}.csv", data)["document_id"] for name, data in (("a", body), ("b", _table())))
    _by_an_earlier_parser(engine, project)
    refused = add(knowledge, project, "a.csv", body, target=other)
    assert (refused["error_code"], refused["document_id"]) == ("KNOWLEDGE_ALREADY_IN_PROJECT", holder)
    assert not _cells(knowledge, project, holder)
    assert add(knowledge, project, "a.csv", body, target=holder)["outcome"] == "READ_AGAIN"


@pytest.mark.parametrize("change", ["", DIFFERENT])
def test_the_same_old_file_twice_at_once_is_read_again_once(engine: Engine, tmp_path: Path, change: str,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), _table()
    document = add(knowledge, project, "t.csv", body, **_place("t.csv"))["document_id"]
    _by_an_earlier_parser(engine, project, change)
    both, real = threading.Barrier(2, timeout=30), knowledge._attempt
    monkeypatch.setattr(knowledge, "_attempt", lambda *values: (both.wait(), real(*values))[1])
    begun = [start(knowledge, project, "t.csv", body, **_place("t.csv")) for _ in range(2)]
    knowledge.close()
    done = [knowledge.job(project, item["id"]) for item in begun]
    assert {item["document_id"] for item in done} == {document}
    assert sorted(str(item["outcome"] or item["error_code"]) for item in done) == [
        "KNOWLEDGE_ALREADY_IN_PROJECT", "NEW_VERSION" if change else "READ_AGAIN"]
    assert knowledge.document(project, document)["version_count"] == (2 if change else 1)


def test_the_original_is_kept_for_the_version_that_was_read_again(engine: Engine, tmp_path: Path) -> None:
    """The bytes belong to version 1, although version 2 is the newest."""
    knowledge, project, bodies = service(engine, tmp_path), new_project(engine), [_table(), _table()]
    document = [add(knowledge, project, "t.csv", body, **_place("t.csv")) for body in bodies][0]["document_id"]
    _by_an_earlier_parser(engine, project)
    knowledge.library.keep_originals(project, True, actor="tester")
    knowledge._projects.left = 3  # type: ignore[attr-defined]
    full = add(knowledge, project, "t.csv", bodies[0], **_place("t.csv"))
    assert (full["outcome"], full["warnings"]) == ("READ_AGAIN", ["READ_AGAIN", "ORIGINAL_NOT_KEPT_BUDGET"])
    _by_an_earlier_parser(engine, project)
    knowledge._projects.left = None  # type: ignore[attr-defined]
    assert add(knowledge, project, "t.csv", bodies[0], **_place("t.csv"))["warnings"] == ["READ_AGAIN"]
    kept = {item["ordinal"]: item["original_kept"] for item in knowledge.document(project, document)["versions"]}
    assert kept == {1: True, 2: False}
    assert knowledge.library.original(project, document, 1)[3] == bodies[0].encode()


def test_two_readings_of_one_kept_file_count_once_and_outlive_the_clean_up(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), _table()
    knowledge.library.keep_originals(project, True, actor="tester")
    document = add(knowledge, project, "t.csv", body, **_place("t.csv"))["document_id"]
    _by_an_earlier_parser(engine, project, DIFFERENT)
    knowledge._projects.left = 0  # type: ignore[attr-defined]
    again = add(knowledge, project, "t.csv", body, **_place("t.csv"))
    assert (again["outcome"], again["warnings"]) == ("NEW_VERSION", ["READ_DIFFERENTLY"]), "the project already holds the bytes"
    state = knowledge.library.originals(project)
    assert (state["files"], state["bytes"]) == (1, len(body.encode()))
    assert _clean_up(knowledge, project) == 1
    assert knowledge.library.original(project, document, 2)[3] == body.encode() and _cells(knowledge, project, document, 2)
    assert add(knowledge, project, "t.csv", body, **_place("t.csv"))["error_code"] == "KNOWLEDGE_ALREADY_IN_PROJECT"


def test_after_the_clean_up_the_old_file_is_a_new_version(engine: Engine, tmp_path: Path) -> None:
    """Another project still has the old reading: the clean-up leaves it, and the new cells do not show there."""
    knowledge, project, other, body = service(engine, tmp_path), new_project(engine), new_project(engine), _table()
    document = add(knowledge, project, "t.csv", body, **_place("t.csv"))["document_id"]
    shared = add(knowledge, other, "t.csv", body)["document_id"]
    assert add(knowledge, project, "t.csv", _table(), **_place("t.csv"))["outcome"] == "NEW_VERSION"
    for item in (project, other):
        _by_an_earlier_parser(engine, item)
    before = knowledge.exact_version(other, shared, 1)
    assert _clean_up(knowledge, project) == 1
    again = add(knowledge, project, "t.csv", body, **_place("t.csv"))
    assert (again["outcome"], again["document_id"], again["warnings"]) == ("NEW_VERSION", document, [])
    assert _cells(knowledge, project, document, 3)
    assert knowledge.exact_version(other, shared, 1) == before and before["source_sha256"] is None
    assert add(knowledge, other, "t.csv", body)["outcome"] == "READ_AGAIN"
    assert _cells(knowledge, other, shared)


def test_the_cells_of_other_bytes_with_the_same_text_stay(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine), str(uuid4())
    bodies = [f"a,b\n{word},1\n", f'a,b\n"{word}",1\n']
    documents = [add(knowledge, project, f"{number}.csv", body)["document_id"] for number, body in enumerate(bodies)]
    whole = [knowledge.exact_version(project, item, 1) for item in documents]
    assert whole[0]["text_sha256"] == whole[1]["text_sha256"] and whole[0]["source_sha256"] != whole[1]["source_sha256"]
    _by_an_earlier_parser(engine, project)
    assert add(knowledge, project, "0.csv", bodies[0])["outcome"] == "READ_AGAIN"
    assert knowledge.exact_version(project, documents[0], 1) == whole[0] and not _cells(knowledge, project, documents[1])


def test_a_later_attempt_that_only_embeds_keeps_the_result(engine: Engine, tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    knowledge, project, body = service(engine, tmp_path), new_project(engine), _table()
    add(knowledge, project, "t.csv", body)
    _by_an_earlier_parser(engine, project)
    real, calls = knowledge._embed, []

    def once(*values: Any) -> str | None:
        calls.append(1)
        if len(calls) == 1:
            raise KnowledgeError("KNOWLEDGE_UNAVAILABLE")
        return real(*values)

    monkeypatch.setattr(knowledge, "_embed", once)
    done = add(knowledge, project, "t.csv", body)
    assert (done["attempts"], done["outcome"], done["warnings"]) == (2, "READ_AGAIN", ["READ_AGAIN"])
