# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""A folder kept for years, on a real database: folder import, original files, review dates, old versions, old documents."""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.folders import MAX_FILES, ListedFile
from pados.project_knowledge.relationships import NewRelationship, RelationshipType
from pados.project_knowledge.service import KnowledgeService
from pados.project_knowledge.versions import OldVersions
from tests.integration.project_knowledge_support import add, new_project, service
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture

LEVEL = DataClassification
FOLDER = "Papers"


def _code(call: Any) -> str:
    with pytest.raises(KnowledgeError) as caught:
        call()
    return caught.value.code


def _run(engine: Engine, sql: str, **values: Any) -> Any:
    with engine.begin() as connection:
        result = connection.execute(text(sql), values)
        return result.scalar() if result.returns_rows else None


def _listed(files: dict[str, str]) -> list[ListedFile]:
    return [ListedFile(path, len(body.encode()), hashlib.sha256(body.encode()).hexdigest()) for path, body in files.items()]


def _plan(knowledge: KnowledgeService, project: str, files: dict[str, str]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    plan = knowledge.library.plan_folder(project, FOLDER, _listed(files))
    return {item["path"]: item for item in plan["files"]}, plan


def _bring(knowledge: KnowledgeService, project: str, path: str, body: str) -> dict[str, Any]:
    return add(knowledge, project, path.rsplit("/", 1)[-1], body, folder=FOLDER, path=path)


# --- a folder chosen again ---------------------------------------------------------------------------------------------
def test_a_folder_chosen_again_brings_only_what_is_new_or_changed(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    first = {"a.md": "alpha one", "sub/a.md": "beta one", "same.txt": "alpha one", "photo.xyz": "x", ".git/config.txt": "y",
             "empty.md": ""}
    states, plan = _plan(knowledge, project, first)
    assert {path: item["state"] for path, item in states.items()} == {
        "a.md": "NEW", "sub/a.md": "NEW", "same.txt": "COPY", "photo.xyz": "REFUSED", ".git/config.txt": "REFUSED",
        "empty.md": "REFUSED"}
    assert states["same.txt"]["same_as"] == "a.md"
    assert (states["photo.xyz"]["code"], states[".git/config.txt"]["code"], states["empty.md"]["code"]) == (
        "KNOWLEDGE_FORMAT_UNSUPPORTED", "KNOWLEDGE_FILE_HIDDEN", "KNOWLEDGE_FILE_EMPTY")
    assert not plan["known_folder"] and plan["gone"] == []
    documents = {path: _bring(knowledge, project, path, first[path])["document_id"] for path in ("a.md", "sub/a.md")}

    again, plan = _plan(knowledge, project, first)
    assert {again[path]["state"] for path in documents} == {"UNCHANGED"} and plan["known_folder"]
    assert plan["counts"]["NEW"] == plan["counts"]["CHANGED"] == 0

    second = {"a.md": "alpha two", "new.md": "gamma"}
    states, plan = _plan(knowledge, project, second)
    assert {path: item["state"] for path, item in states.items()} == {"a.md": "CHANGED", "new.md": "NEW"}
    assert [item["path"] for item in plan["gone"]] == ["sub/a.md"]
    changed = _bring(knowledge, project, "a.md", second["a.md"])
    assert changed["status"] == "SUCCEEDED" and changed["document_id"] == documents["a.md"]
    assert knowledge.document(project, documents["a.md"])["latest_version"]["ordinal"] == 2
    assert knowledge.document(project, documents["sub/a.md"])["status"] == "ACTIVE", "a file that is gone is only listed"
    assert _plan(knowledge, project, {"a.md": "alpha one"})[0]["a.md"]["state"] == "OLDER"


def test_a_renamed_file_stays_the_same_document(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    document = _bring(knowledge, project, "old name.md", "one text")["document_id"]
    files = {"new name.md": "one text"}
    states, plan = _plan(knowledge, project, files)
    assert states["new name.md"]["state"] == "KNOWN" and plan["gone"] == []
    assert knowledge.library.link_folder(project, FOLDER, _listed(files)) == 1
    assert _plan(knowledge, project, files)[0]["new name.md"]["state"] == "UNCHANGED"
    assert _bring(knowledge, project, "new name.md", "a later text")["document_id"] == document


def test_the_folder_does_not_tell_what_another_project_holds(engine: Engine, tmp_path: Path) -> None:
    knowledge, one, two = service(engine, tmp_path), new_project(engine), new_project(engine)
    _bring(knowledge, one, "a.md", "only the first project")
    assert _plan(knowledge, two, {"a.md": "only the first project"})[0]["a.md"]["state"] == "NEW"
    assert _code(lambda: _plan(knowledge, str(uuid4()), {"a.md": "x"})) == "KNOWLEDGE_PROJECT_NOT_FOUND"


@pytest.mark.parametrize("path", ["../a.md", "/a.md", "a//b.md", "C:/a.md", "a\\b.md", "x" * 401 + ".md"])
def test_a_path_that_leaves_the_folder_is_refused(engine: Engine, tmp_path: Path, path: str) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    assert _plan(knowledge, project, {path: "x"})[0][path]["code"] == "KNOWLEDGE_FILE_NAME_INVALID"
    assert _code(lambda: add(knowledge, project, "a.md", "x", folder=FOLDER, path=path)) in {
        "KNOWLEDGE_FILE_NAME_INVALID", "KNOWLEDGE_REQUEST_INVALID"}


def test_a_listing_is_bounded_and_consistent(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    digest = "0" * 64
    many = [ListedFile(f"{number}.md", 1, digest) for number in range(MAX_FILES + 1)]
    plan = knowledge.library.plan_folder
    assert _code(lambda: plan(project, FOLDER, many)) == "KNOWLEDGE_FOLDER_TOO_LARGE"
    assert _code(lambda: plan(project, FOLDER, [ListedFile("a.md", 1, digest)] * 2)) == "KNOWLEDGE_REQUEST_INVALID"
    assert _code(lambda: plan(project, "", [ListedFile("a.md", 1, digest)])) == "KNOWLEDGE_FOLDER_NAME_INVALID"


# --- original files ------------------------------------------------------------------------------------------------------
def test_original_files_are_kept_only_by_choice_and_go_with_the_last_reference(engine: Engine, tmp_path: Path) -> None:
    knowledge, one, two = service(engine, tmp_path), new_project(engine), new_project(engine)
    body = f"original {uuid4()}\n"
    digest = hashlib.sha256(body.encode()).hexdigest()

    def stored() -> int:
        return int(_run(engine, "SELECT count(*) FROM corpus_originals WHERE content_hash = :h", h=digest))

    before = add(knowledge, one, "before.md", f"before {body}")["document_id"]
    assert _code(lambda: knowledge.library.original(one, before, 1)) == "KNOWLEDGE_ORIGINAL_NOT_KEPT"
    for project in (one, two):
        assert knowledge.library.keep_originals(project, True, actor="tester")["keep"]
    first, second = (add(knowledge, project, "a.md", body)["document_id"] for project in (one, two))
    assert knowledge.library.original(one, first, 1) == ("a.md", "text/markdown", digest, body.encode())
    assert knowledge.document(one, first)["versions"][0]["original_kept"] is True
    assert knowledge.document(one, before)["versions"][0]["original_kept"] is False
    assert knowledge.library.originals(one)["files"] == 1 and stored() == 1
    assert _code(lambda: knowledge.library.original(two, first, 1)) == "KNOWLEDGE_NOT_FOUND"
    knowledge.remove(one, first, confirmation=knowledge.removal_preview(one, first)["confirmation"], actor="tester")
    assert stored() == 1 and knowledge.library.original(two, second, 1)[3] == body.encode()
    assert knowledge.library.delete_originals(two) == {"files": 1, "bytes": len(body.encode())}
    assert stored() == 0 and knowledge.document(two, second)["versions"][0]["original_kept"] is False
    assert knowledge.search(two, "original", ceiling=LEVEL.RESTRICTED, limit=5)["results"], "the text stays"


def test_a_full_budget_keeps_the_text_and_says_that_the_file_is_not_kept(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    knowledge.library.keep_originals(project, True, actor="tester")
    knowledge.library._projects.left = 10  # type: ignore[attr-defined]
    job = add(knowledge, project, "a.md", "more than ten bytes")
    assert job["status"] == "SUCCEEDED" and "ORIGINAL_NOT_KEPT_BUDGET" in job["warnings"]
    assert knowledge.library.originals(project)["files"] == 0


# --- review dates and the document search --------------------------------------------------------------------------------
def test_a_review_date_selects_what_a_person_wanted_to_look_at_again(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    due, later, never = (add(knowledge, project, f"{name}.md", name)["document_id"] for name in ("due", "later", "never"))
    knowledge.library.set_review(project, due, date.today() - timedelta(days=1), actor="tester")
    knowledge.library.set_review(project, later, date.today() + timedelta(days=30), actor="tester")

    def listed(**options: Any) -> list[str]:
        return [item["id"] for item in knowledge.list_documents(project, archived=False, limit=10, offset=0,
                                                                **options)["documents"]]

    assert listed(review_due=True) == [due] and set(listed()) == {due, later, never}
    knowledge.library.set_review(project, due, None, actor="tester")
    assert listed(review_due=True) == [] and knowledge.document(project, due)["review_on"] is None


def test_documents_are_found_by_the_words_of_their_title(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    for name in ("Annual report 2024", "Annual plan", "100% cotton", "年度報告"):
        add(knowledge, project, f"{name}.md", name, title=name)

    def titles(words: str) -> set[str]:
        return {item["title"] for item in knowledge.list_documents(project, archived=False, limit=10, offset=0,
                                                                   title=words)["documents"]}

    assert titles("report ANNUAL") == {"Annual report 2024"} and titles("0%") == {"100% cotton"}
    assert titles("報告") == {"年度報告"} and titles("_") == set() and titles("\\") == set()


# --- old versions --------------------------------------------------------------------------------------------------------
def _versions(knowledge: KnowledgeService, project: str, name: str, count: int) -> str:
    document = add(knowledge, project, f"{name}.md", f"{name} text 1")["document_id"]
    for number in range(2, count + 1):
        add(knowledge, project, f"{name}.md", f"{name} text {number}", target=document)
    return str(document)


def _evidence(knowledge: KnowledgeService, project: str, query: str) -> str:
    return str(knowledge.search(project, query, ceiling=LEVEL.RESTRICTED, limit=1)["results"][0]["evidence_id"])


def test_old_versions_that_nothing_names_are_removed_after_confirmation(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    knowledge.library.keep_originals(project, True, actor="tester")
    word = f"w{uuid4().hex[:8]}"
    document = _versions(knowledge, project, word, 4)
    rule = OldVersions(keep=2)
    seen = knowledge.library.old_versions(project, rule)
    assert [item["version"] for item in seen["removes"]] == [1, 2] and seen["kept_named"] == []
    assert _code(lambda: knowledge.library.remove_old_versions(project, rule, confirmation="0" * 64, actor="t")) == \
        "KNOWLEDGE_PREVIEW_STALE"
    done = knowledge.library.remove_old_versions(project, rule, confirmation=seen["confirmation"], actor="tester")
    assert done == {"versions": 2, "documents": 1}
    assert {item["ordinal"] for item in knowledge.document(project, document)["versions"]} == {3, 4}
    assert _run(engine, "SELECT count(*) FROM corpus_pages WHERE normalized_text LIKE :w", w=f"{word} text%") == 2
    assert knowledge.library.originals(project)["files"] == 2
    assert knowledge.library.old_versions(project, OldVersions(keep=1, older_than_days=1))["removes"] == []


def test_a_version_that_a_citation_a_relationship_or_a_request_names_stays(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    names = [f"{kind}{uuid4().hex[:6]}" for kind in ("cited", "related", "digest", "input", "free")]
    cited, related, digest, asked, free = names
    documents = {name: add(knowledge, project, f"{name}.md", f"{name} text 1")["document_id"] for name in names}
    passage, linked = _evidence(knowledge, project, cited), _evidence(knowledge, project, related)
    knowledge.relate(project, NewRelationship(
        UUID(documents[related]), UUID(documents[free]), RelationshipType.CITES, (UUID(linked),)), actor="tester")
    for name in names:
        add(knowledge, project, f"{name}.md", f"{name} text 2", target=documents[name])
    first = hashlib.sha256(f"{digest} text 1".encode()).hexdigest()
    records = {"cites": [passage.upper()], "made_from": f"file sha256:{first}",
               "deep": [{"documents": [{"document_id": documents[asked], "version": 1}]}]}
    _run(engine, "INSERT INTO control_sync_events(project_id, event_type, payload_json) "
                 "VALUES (CAST(:p AS uuid), 'test', CAST(:m AS jsonb))", p=project, m=json.dumps(records))
    seen = knowledge.library.old_versions(project, OldVersions())
    assert [item["title"] for item in seen["removes"]] == [free]
    assert {item["title"] for item in seen["kept_named"]} == {cited, related, digest, asked}


def test_a_failed_look_for_references_removes_nothing(engine: Engine, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    _versions(knowledge, project, "unknown", 2)
    monkeypatch.setattr("pados.project_knowledge.references._COLUMNS", "SELECT 'missing_table', 'x', false")
    assert _code(lambda: knowledge.library.old_versions(project, OldVersions())) == "KNOWLEDGE_REFERENCES_UNKNOWN"


# --- documents without a project -------------------------------------------------------------------------------------------
def _orphan(engine: Engine, knowledge: KnowledgeService, body: str, recorded: str | None = None) -> str:
    """What an early installation left: stored content, and no project that holds it."""
    project = new_project(engine)
    document = add(knowledge, project, "old.md", body)["document_id"]
    canonical = _run(engine, "SELECT document_id FROM corpus_project_documents WHERE id = CAST(:d AS uuid)", d=document)
    _run(engine, "DELETE FROM corpus_project_documents WHERE id = CAST(:d AS uuid)", d=document)
    _run(engine, "UPDATE corpus_documents SET project_id = CAST(:p AS uuid) WHERE id = :c", p=recorded, c=canonical)
    return str(canonical)


def test_a_document_without_a_project_is_given_to_one_by_a_person(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine, "CONFIDENTIAL")
    word = f"orphan{uuid4().hex[:8]}"
    old = _orphan(engine, knowledge, f"{word} text")
    assert old in {item["id"] for item in knowledge.library.unlinked()["documents"]}
    link = knowledge.library.link
    assert _code(lambda: link(project, old, LEVEL.PUBLIC, actor="t")) == "KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT"
    document = link(project, old, LEVEL.RESTRICTED, actor="tester")
    found = knowledge.search(project, word, ceiling=LEVEL.RESTRICTED, limit=5)["results"]
    assert [item["document_id"] for item in found] == [document]
    assert knowledge.document(project, document)["classification"] == "RESTRICTED"
    assert old not in {item["id"] for item in knowledge.library.unlinked()["documents"]}
    assert _code(lambda: link(new_project(engine), old, LEVEL.RESTRICTED, actor="t")) == "KNOWLEDGE_NOT_FOUND"


def test_a_document_recorded_for_another_project_is_not_handed_over(engine: Engine, tmp_path: Path) -> None:
    knowledge, owner, project = service(engine, tmp_path), new_project(engine), new_project(engine)
    old = _orphan(engine, knowledge, f"owned {uuid4()}", recorded=owner)
    assert _code(lambda: knowledge.library.link(project, old, LEVEL.INTERNAL, actor="t")) == \
        "KNOWLEDGE_BELONGS_TO_OTHER_PROJECT"
    assert UUID(knowledge.library.link(owner, old, LEVEL.INTERNAL, actor="t"))
