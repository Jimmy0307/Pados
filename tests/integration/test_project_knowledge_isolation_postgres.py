# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""Two projects, one stored document: nothing a project can call tells it that the other one exists.

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database migrated to every head).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pados.corpus import project_reads
from pados.corpus.associations import Provenance
from pados.chat.context import SEARCH, SELECTED, UNREADABLE, ContextRequest
from pados.chat.knowledge_source import ABOVE_LEVEL, KnowledgeSource
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import PARSER_VERSION, OcrSettings, extract
from pados.project_knowledge.formats import format_of
from pados.project_knowledge.publishing import NewContent, publish
from pados.project_knowledge.relationships import NewRelationship, RelationshipType
from pados.project_knowledge.service import KnowledgeService
from tests.integration.project_knowledge_support import WordEmbedder, add, new_project, service
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture

LEVEL = DataClassification
_VOLATILE = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{27}|\d{4}-\d\d-\d\dT[^\"]+")


def _everything(knowledge: KnowledgeService, project: str, query: str) -> str:
    """All a project can read, with ids and times blanked."""
    listed = knowledge.list_documents(project, archived=False, limit=50, offset=0)
    documents = [item["id"] for item in listed["documents"]]
    hits = knowledge.search(project, query, ceiling=LEVEL.RESTRICTED, limit=20)
    seen = [listed, knowledge.jobs(project), knowledge.relationships(project, None), hits,
            [knowledge.document(project, item) for item in documents],
            [knowledge.removal_preview(project, item)["removes"] for item in documents],
            [knowledge.unit(project, item, 1, 1) for item in documents],
            [knowledge.evidence(project, hit["evidence_id"]) for hit in hits["results"]]]
    return _VOLATILE.sub("*", json.dumps(seen, sort_keys=True))


def _versions(engine: Engine, project: str) -> set[UUID]:
    with engine.connect() as connection:
        return set(connection.execute(text("SELECT document_version_id FROM corpus_project_document_versions "
                                           "WHERE project_id = :p"), {"p": UUID(project)}).scalars())


def test_importing_known_bytes_looks_exactly_like_importing_new_ones(engine: Engine, tmp_path: Path) -> None:
    """The same import into a project before and after another project stored the bytes: every answer is equal."""
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    body = f"# Heading\n\nText with {word}."
    first, second = new_project(engine), new_project(engine)
    add(knowledge, first, "report.md", body)
    before = _everything(knowledge, first, word)
    document = knowledge.list_documents(first, archived=False, limit=1, offset=0)["documents"][0]["id"]
    embedder = knowledge.embedder
    assert isinstance(embedder, WordEmbedder)
    knowledge.update_metadata(first, document, title="SECRET TITLE", tags=["secret-tag"], notes="secret note",
                              archived=False, actor="secret-person")
    computed = embedder.texts
    add(knowledge, second, "report.md", body)
    assert embedder.texts > computed  # the vectors are computed again: no time difference to notice
    assert _everything(knowledge, second, word) == before
    assert _versions(engine, first) == _versions(engine, second)  # and yet the content is stored once


def test_the_same_bytes_read_as_another_format_do_not_show_the_first_reading(engine: Engine, tmp_path: Path) -> None:
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    first, second = new_project(engine), new_project(engine)
    add(knowledge, first, "table.txt", f"a,b\n{word},2\n")
    add(knowledge, second, "table.csv", f"a,b\n{word},2\n")
    [hit] = knowledge.search(second, word, ceiling=LEVEL.RESTRICTED, limit=5)["results"]
    version = knowledge.document(second, hit["document_id"])["versions"][0]
    assert (hit["anchor"]["kind"], version["format"], len(version["content_hash"])) == ("cells", "CSV", 64)


def test_a_version_the_other_project_added_is_invisible(engine: Engine, tmp_path: Path) -> None:
    knowledge, shared, private = service(engine, tmp_path), f"s{uuid4().hex}", f"p{uuid4().hex}"
    first, second = new_project(engine), new_project(engine)
    mine = add(knowledge, second, "shared.md", shared)["document_id"]
    theirs = add(knowledge, first, "shared.md", shared)["document_id"]
    add(knowledge, first, "next.md", private, target=theirs)
    assert knowledge.document(second, mine)["version_count"] == 1
    assert private not in _everything(knowledge, second, shared)
    assert private not in str(knowledge.search(second, private, ceiling=LEVEL.RESTRICTED, limit=5)["results"])
    assert knowledge.search(second, shared, ceiling=LEVEL.RESTRICTED, limit=5)["results"][0]["version"] == 1


def _ids(knowledge: KnowledgeService, project: str, word: str) -> dict[str, str]:
    [hit] = knowledge.search(project, word, ceiling=LEVEL.RESTRICTED, limit=5)["results"]
    other = add(knowledge, project, "other.md", f"other {uuid4()}")
    link = knowledge.relate(project, NewRelationship(UUID(hit["document_id"]), UUID(other["document_id"]),
                                                     RelationshipType.RELATED), actor="t")
    return {"document": hit["document_id"], "evidence": hit["evidence_id"], "job": other["id"], "link": link["id"]}


_CALLS: dict[str, Callable[[KnowledgeService, str, dict[str, str]], Any]] = {
    "document": lambda k, p, i: k.document(p, i["document"]),
    "unit": lambda k, p, i: k.unit(p, i["document"], 1, 1),
    "evidence": lambda k, p, i: k.evidence(p, i["evidence"]),
    "preview": lambda k, p, i: k.removal_preview(p, i["document"]),
    "remove": lambda k, p, i: k.remove(p, i["document"], confirmation="0" * 64, actor="t"),
    "metadata": lambda k, p, i: k.update_metadata(p, i["document"], title="x", tags=[], notes="", archived=False,
                                                  actor="t"),
    "classify": lambda k, p, i: k.classify(p, i["document"], LEVEL.RESTRICTED, actor="t", may_lower=True),
    "reindex": lambda k, p, i: k.reindex(p, i["document"], actor="t"),
    "new version": lambda k, p, i: add(k, p, "x.md", "x", target=i["document"]),
    "job": lambda k, p, i: k.job(p, i["job"]),
    "retry": lambda k, p, i: k.retry(p, i["job"]),
    "cancel": lambda k, p, i: k.cancel(p, i["job"]),
    "confirm": lambda k, p, i: k.decide_relationship(p, i["link"], confirm=True, actor="t"),
    "delete link": lambda k, p, i: k.delete_relationship(p, i["link"]),
    "relate": lambda k, p, i: k.relate(p, NewRelationship(UUID(i["document"]), uuid4(), RelationshipType.RELATED),
                                       actor="t"),
}


@pytest.mark.parametrize("call", sorted(_CALLS))
def test_an_id_of_another_project_answers_like_an_id_that_does_not_exist(
        engine: Engine, tmp_path: Path, call: str) -> None:
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    owner, asking = new_project(engine), new_project(engine)
    add(knowledge, owner, "a.md", word)
    real = _ids(knowledge, owner, word)
    before = _everything(knowledge, owner, word)
    answers = []
    for ids in (real, {key: str(uuid4()) for key in real}, {key: "not-an-id" for key in real}):
        if call == "relate" and ids["document"] == "not-an-id":
            continue  # the route's own schema refuses it
        with pytest.raises(KnowledgeError) as caught:
            _CALLS[call](knowledge, asking, ids)
        answers.append((caught.value.code, caught.value.document_id, str(caught.value)))
    assert set(answers) == {("KNOWLEDGE_NOT_FOUND", None, "KNOWLEDGE_NOT_FOUND")}
    assert _everything(knowledge, owner, word) == before


def test_holding_the_same_document_does_not_open_the_other_projects_ids(engine: Engine, tmp_path: Path) -> None:
    """Both hold the version; the other project's document id is still not an id here."""
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    first, second = new_project(engine), new_project(engine)
    theirs = add(knowledge, first, "a.md", word)["document_id"]
    mine = add(knowledge, second, "a.md", word)["document_id"]
    assert mine != theirs
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_NOT_FOUND"):
        knowledge.document(second, theirs)


def test_removing_from_one_project_keeps_the_other_and_answers_the_same(engine: Engine, tmp_path: Path) -> None:
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    projects = [new_project(engine), new_project(engine)]
    documents = [add(knowledge, project, "a.md", word)["document_id"] for project in projects]
    kept = _everything(knowledge, projects[1], word)
    answers = []
    for project, document in zip(projects, documents, strict=True):
        if project == projects[1]:
            assert _everything(knowledge, project, word) == kept
        preview = knowledge.removal_preview(project, document)
        answers.append(knowledge.remove(project, document, confirmation=preview["confirmation"], actor="t"))
    assert [item.pop("document_id") for item in answers] == documents
    assert answers[0] == answers[1]  # shared first, last holder second: the answers do not differ
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM corpus_chunks WHERE normalized_text = :w"),
                                  {"w": word}).scalar() == 0


def test_each_project_keeps_its_own_classification(engine: Engine, tmp_path: Path) -> None:
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    open_project, strict = new_project(engine, "PUBLIC"), new_project(engine, "CONFIDENTIAL")
    add(knowledge, strict, "a.md", word)
    mine = add(knowledge, open_project, "a.md", word)
    assert knowledge.document(open_project, mine["document_id"])["classification"] == "PUBLIC"

    def found(project: str, ceiling: LEVEL) -> tuple[int, int]:
        answer = knowledge.search(project, word, ceiling=ceiling, limit=5)
        return len(answer["results"]), answer["withheld_documents"]

    assert found(open_project, LEVEL.PUBLIC) == (1, 0)
    assert found(strict, LEVEL.INTERNAL) == (0, 1) and found(strict, LEVEL.CONFIDENTIAL) == (1, 0)
    knowledge.classify(open_project, mine["document_id"], LEVEL.RESTRICTED, actor="t", may_lower=False)
    assert found(open_project, LEVEL.CONFIDENTIAL) == (0, 1) and found(strict, LEVEL.CONFIDENTIAL) == (1, 0)


def test_a_level_is_never_lowered_silently(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine, "INTERNAL")
    body = f"x {uuid4()}"

    def refused(call: Callable[[], Any]) -> str:
        with pytest.raises(KnowledgeError) as caught:
            call()
        return caught.value.code

    assert refused(lambda: add(knowledge, project, "a.md", body, classification=LEVEL.PUBLIC)
                   ) == "KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT"
    document = add(knowledge, project, "a.md", body, classification=LEVEL.RESTRICTED)["document_id"]
    assert refused(lambda: add(knowledge, project, "b.md", f"y {uuid4()}", target=document,
                               classification=LEVEL.INTERNAL)) == "KNOWLEDGE_CLASSIFICATION_CONFLICT"
    add(knowledge, project, "b.md", f"y {uuid4()}", target=document)
    assert knowledge.document(project, document)["classification"] == "RESTRICTED"

    def classify(level: LEVEL, may_lower: bool) -> Any:
        return knowledge.classify(project, document, level, actor="t", may_lower=may_lower)

    assert refused(lambda: classify(LEVEL.INTERNAL, False)) == "KNOWLEDGE_CLASSIFICATION_LOWERING"
    assert refused(lambda: classify(LEVEL.PUBLIC, True)) == "KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT"
    assert classify(LEVEL.INTERNAL, True)["classification"] == "INTERNAL"


def test_raising_the_project_level_raises_every_document_in_it(engine: Engine, tmp_path: Path) -> None:
    knowledge, project, word = service(engine, tmp_path), new_project(engine, "INTERNAL"), f"w{uuid4().hex}"
    add(knowledge, project, "a.md", word)
    with engine.begin() as connection:
        connection.execute(text("UPDATE projects SET classification = 'CONFIDENTIAL' WHERE id = :p"),
                           {"p": UUID(project)})
    assert knowledge.search(project, word, ceiling=LEVEL.INTERNAL, limit=5)["results"] == []


def test_proposals_never_cross_projects(engine: Engine, tmp_path: Path) -> None:
    knowledge, doi = service(engine, tmp_path), f"10.1234/{uuid4().hex}"
    first, second = new_project(engine), new_project(engine)
    add(knowledge, first, "a.md", f"DOI: {doi}")
    add(knowledge, second, "b.md", f"other text, DOI: {doi}")
    assert knowledge.propose_relationships(first, actor="t") == knowledge.propose_relationships(second, actor="t") == 0


def _content(body: str) -> NewContent:
    data = body.encode()
    item = format_of("a.md")
    return NewContent(item, hashlib.sha256(data).hexdigest(), len(data), extract(item, data, OcrSettings()))


def test_two_versions_imported_at_once_as_two_files_stay_two_documents_with_their_levels(
        engine: Engine, tmp_path: Path) -> None:
    """Project A holds both as versions of one document. That must not join them in project B."""
    knowledge, owner, project = service(engine, tmp_path), new_project(engine), new_project(engine)
    bodies = [f"one {uuid4()}", f"two {uuid4()}"]
    document = add(knowledge, owner, "v1.md", bodies[0])["document_id"]
    add(knowledge, owner, "v2.md", bodies[1], target=document)
    contents, levels = [_content(body) for body in bodies], (LEVEL.INTERNAL, LEVEL.RESTRICTED)

    def store(index: int) -> UUID:
        with Session(engine) as session:
            found, _ = publish(session, UUID(project), contents[index],
                               Provenance(f"{index}.md", f"file {index}", "t", levels[index]), None)
            time.sleep(0.5)  # both are inside their transaction at the same time
            session.commit()
            return found

    with ThreadPoolExecutor(2) as pool:
        made = list(pool.map(store, (0, 1)))
    assert made[0] != made[1]
    assert [knowledge.document(project, str(item))["classification"] for item in made] == ["INTERNAL", "RESTRICTED"]


def test_an_evidence_id_of_another_project_is_unknown_even_when_both_hold_the_bytes(
        engine: Engine, tmp_path: Path) -> None:
    knowledge, word = service(engine, tmp_path), f"w{uuid4().hex}"
    first, second = new_project(engine), new_project(engine)
    ids = []
    for project in (first, second):
        add(knowledge, project, "a.md", word)
        hit = knowledge.search(project, word, ceiling=LEVEL.RESTRICTED, limit=1)["results"][0]
        shown = knowledge.unit(project, hit["document_id"], 1, 1)["evidence"][0]["id"]
        assert shown == hit["evidence_id"] and knowledge.evidence(project, shown)["quote"] == word
        ids.append(shown)
    assert ids[0] != ids[1]
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_NOT_FOUND"):
        knowledge.evidence(second, ids[0])
    with Session(engine) as session:  # the operator API reads the same way
        assert project_reads.evidence(session, UUID(second), UUID(ids[1])) is not None
        assert project_reads.evidence(session, UUID(second), UUID(ids[0])) is None
        rows = [project_reads.keyword_search(session, UUID(item), word, limit=5)[0] for item in (first, second)]
    for key in ("id", "document_id", "document_version_id", "page_id", "chunk_id"):
        assert rows[0][key] != rows[1][key]


def test_what_another_project_recorded_about_its_reading_stays_there(engine: Engine, tmp_path: Path) -> None:
    knowledge, body = service(engine, tmp_path), f"text {uuid4()}"
    first, second = new_project(engine), new_project(engine)
    add(knowledge, first, "a.md", body)
    with engine.begin() as connection:  # as an operator import leaves it
        connection.execute(text("UPDATE corpus_document_versions SET warnings = '[\"THEIRS\"]', parser_version = 'theirs', "
                                "normalized_text_hash = NULL WHERE content_hash = :h"),
                           {"h": hashlib.sha256(body.encode()).hexdigest()})
    mine = add(knowledge, second, "a.md", body)["document_id"]
    version = knowledge.document(second, mine)["versions"][0]
    assert (version["warnings"], version["parser_version"]) == ([], PARSER_VERSION)
    twin = add(knowledge, second, "a.txt", body + "\n")["document_id"]
    assert knowledge.propose_relationships(second, actor="t") == 1  # the signals were completed, too
    assert {row["signal"] for row in knowledge.relationships(second, twin)} == {"DUPLICATE_TEXT"}


def test_an_edit_shows_the_stricter_project_level(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine, "INTERNAL")
    document = add(knowledge, project, "a.md", f"x {uuid4()}")["document_id"]
    with engine.begin() as connection:
        connection.execute(text("UPDATE projects SET classification = 'CONFIDENTIAL' WHERE id = :p"), {"p": UUID(project)})
    edited = knowledge.update_metadata(project, document, title="t", tags=[], notes="", archived=False, actor="t")
    assert edited["classification"] == "CONFIDENTIAL"


def test_a_conversation_gets_only_its_own_project_and_only_its_level(engine: Engine, tmp_path: Path) -> None:
    knowledge = service(engine, tmp_path)
    mine, other = new_project(engine), new_project(engine)
    add(knowledge, mine, "open.md", b"# Pump\nThe turbine seal lasts 400 hours.\n")
    add(knowledge, mine, "closed.md", b"# Pump\nThe turbine seal supplier is secret.\n", classification=LEVEL.RESTRICTED)
    add(knowledge, other, "foreign.md", b"# Pump\nThe turbine seal of another project.\n")
    found = KnowledgeSource(knowledge).retrieve(ContextRequest(mine, "turbine seal", SEARCH, (), 2000, LEVEL.INTERNAL))
    assert {item.document for item in found.passages} == {"open.md"} and "400 hours" in found.passages[0].text
    assert [item.reason for item in found.omissions] == [ABOVE_LEVEL]


def test_chosen_documents_are_read_in_order_and_never_from_another_project(engine: Engine, tmp_path: Path) -> None:
    knowledge = service(engine, tmp_path)
    mine, other = new_project(engine), new_project(engine)
    text_of = "\n\n".join(f"# Part {number}\n" + f"The valve {number} is checked weekly. " * 20 for number in range(6))
    chosen = add(knowledge, mine, "valves.md", text_of)["document_id"]
    add(knowledge, mine, "unchosen.md", "# Valve\nNot asked for.\n")
    closed = add(knowledge, mine, "closed.md", "# Valve\nSecret valve.\n", classification=LEVEL.RESTRICTED)["document_id"]
    foreign = add(knowledge, other, "foreign.md", "# Valve\nThe valve of another project.\n")["document_id"]
    request = ContextRequest(mine, "valve", SELECTED, (), 4000, LEVEL.INTERNAL, knowledge_documents=(chosen, closed, foreign))
    found = KnowledgeSource(knowledge).retrieve(request)
    assert {item.document for item in found.passages} == {"valves.md"}
    parts = [int(item.text.split("Part ")[1][0]) for item in found.passages if "Part " in item.text]
    assert parts == sorted(parts) and set(parts) == set(range(6))
    assert {item.reason for item in found.omissions} == {ABOVE_LEVEL, UNREADABLE}
    assert knowledge.reading_order(mine, [foreign], limit=10) == []


def test_levels_name_the_strictest_record_of_the_asking_project_only(engine: Engine, tmp_path: Path) -> None:
    knowledge, body = service(engine, tmp_path), f"deal {uuid4().hex}"
    digest = hashlib.sha256(body.encode()).hexdigest()
    first, second = new_project(engine), new_project(engine)
    document = add(knowledge, first, "deal.md", body)["document_id"]
    knowledge.classify(first, document, LEVEL.CONFIDENTIAL, actor="t", may_lower=True)
    assert knowledge.levels(first, document_ids=[document], hashes=[digest]) == {
        document: LEVEL.CONFIDENTIAL, digest: LEVEL.CONFIDENTIAL}
    assert knowledge.levels(second, document_ids=[document], hashes=[digest]) == {}


def test_removed_content_keeps_its_level_until_it_is_imported_again(engine: Engine, tmp_path: Path) -> None:
    knowledge, body = service(engine, tmp_path), f"deal {uuid4().hex}"
    digest = hashlib.sha256(body.encode()).hexdigest()
    mine, other = new_project(engine), new_project(engine)
    document = add(knowledge, mine, "deal.md", body)["document_id"]
    knowledge.classify(mine, document, LEVEL.RESTRICTED, actor="t", may_lower=True)
    knowledge.remove(mine, document, confirmation=knowledge.removal_preview(mine, document)["confirmation"], actor="t")
    assert knowledge.levels(mine, document_ids=[document], hashes=[digest]) == {digest: LEVEL.RESTRICTED}
    assert knowledge.levels(other, document_ids=[], hashes=[digest]) == {}
    same_file = [{"sha256": digest}]
    assert KnowledgeSource(knowledge).still_allowed(mine, same_file, LEVEL.INTERNAL) == [False]
    again = add(knowledge, mine, "deal.md", body)["document_id"]
    knowledge.classify(mine, again, LEVEL.INTERNAL, actor="t", may_lower=True)
    assert KnowledgeSource(knowledge).still_allowed(mine, same_file, LEVEL.INTERNAL) == [True]
