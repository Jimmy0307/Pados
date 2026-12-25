# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Work and the general search find memories by meaning, and never one that belongs elsewhere (PostgreSQL)."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.memory import service
from pados.memory.packet import assemble_context_packet
from pados.memory.related import NOTHING, Related, lending, related_to
from pados.memory.retrieval import RetrievalRequest, retrieve_with_budget, search_memory
from pados.memory.task_query import fitting_memory_ids
from pados.memory_desk.indexer import MemoryIndexer
from pados.memory_desk.meaning import MAX_FAILED_BATCHES, _related, ask, index_some, read_some, unread_projects
from pados.memory_desk.work import WorkMemories
from pados.product_loop.state import P6_19BStateGateway
from pados.project_knowledge.indexing import BATCH
from pados.project_knowledge.tools import TEXT_REFUSED, ToolError
from pados.work_management import text_search
from tests.integration.test_memory_desk_postgres import Related as Model
from tests.integration.test_memory_search_postgres import remember
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401

Scope = Callable[[], AbstractContextManager[Session]]
ASKED = "Make a safety copy"  # no word of it is in a memory; the model knows that it is about a backup


@pytest.fixture
def project(session: Session, tmp_path: Path) -> str:
    return _project(session, tmp_path / "ws")


@pytest.fixture
def scope(session: Session) -> Scope:
    @contextmanager
    def opened() -> Iterator[Session]:
        with session.begin_nested():
            yield session
    return opened


def _read(scope: Scope, model: Model) -> None:
    assert MemoryIndexer(scope, model).look_once() is None


def _others(session: Session, project: str, tmp_path: Path) -> list[str]:
    """What work of this project may never be given: another project's, higher, unconfirmed, outdated, replaced."""
    other, high = _project(session, tmp_path / "other"), _project(session, tmp_path / "high")
    session.execute(text("UPDATE projects SET classification = 'restricted' WHERE id = CAST(:p AS uuid)"), {"p": high})
    stale = remember(session, project, "Old backup", "Ran at nine.")
    service.mark_memory_stale(session, memory_id=stale)
    return [remember(session, other, "Backup there", "Runs at one."), remember(session, high, "Backup of the board", "Runs at two."),
            remember(session, project, "Backup idea", "Nobody confirmed it.", confirm=False), stale]


def test_work_finds_a_memory_by_meaning_and_never_one_that_it_may_not_have(
        session: Session, project: str, scope: Scope, tmp_path: Path) -> None:
    wanted = remember(session, project, "Nightly backup", "Runs at ten.")
    foreign = _others(session, project, tmp_path)
    model = Model()
    _read(scope, model)
    assert fitting_memory_ids(session, project, ASKED, 12) == []  # the words alone find nothing
    found = WorkMemories(scope, lambda: model).find(project, ASKED)
    assert found == Related((wanted,), "HYBRID", None)
    assert fitting_memory_ids(session, project, ASKED, 12, found) == [wanted]
    # Even a finder that names the others does not bring them in: the memory search reads and judges each one again.
    wrong = Related((*foreign, wanted), "HYBRID")
    assert fitting_memory_ids(session, project, ASKED, 12, wrong) == [wanted]
    packet = assemble_context_packet(session, request=RetrievalRequest(
        project_id=project, query=ASKED, purpose="worker-job", max_tokens=2400, related=wrong.ids), request_id="r")
    given = session.execute(text("SELECT source_memory_id::text, reason FROM context_packet_items WHERE context_packet_id = CAST(:p AS uuid)"),
                            {"p": packet["context_packet"]["packet_id"]}).all()
    assert [tuple(row) for row in given] == [(wanted, "meaning")]


def test_a_memory_found_by_words_stays_and_one_found_twice_comes_first(session: Session, project: str, scope: Scope) -> None:
    both = remember(session, project, "Backup copy", "Runs at ten.")
    words = remember(session, project, "Safety shoes", "Wear them in the hall.")
    meaning = remember(session, project, "Nightly backup", "Runs at four.")
    model = Model()
    _read(scope, model)
    found = WorkMemories(scope, lambda: model).find(project, ASKED)
    ranked = fitting_memory_ids(session, project, ASKED, 12, found)
    assert ranked[0] == both and set(ranked) == {both, words, meaning}


@pytest.mark.parametrize(("by_words", "by_meaning"), [("A place", "Z place"), ("Z place", "A place")])
def test_the_best_match_by_words_keeps_the_only_place_whatever_the_titles_are(
        session: Session, project: str, by_words: str, by_meaning: str) -> None:
    words = remember(session, project, by_words, "Zanzibar restore runs at ten.")
    meaning = remember(session, project, by_meaning, "Something else that is near.")
    request = RetrievalRequest(project_id=project, query="zanzibar restore", purpose="worker-job", max_tokens=2400, related=(meaning,))
    ranked = search_memory(session, request)
    assert [item.memory_id for item in ranked] == [words, meaning]
    one = retrieve_with_budget(session, replace(request, max_tokens=800 + ranked[0].estimated_tokens))
    assert [item.memory_id for item in one.selected] == [words]


@pytest.mark.parametrize("model", [None, Model("MODEL_DIR_MISSING")])
def test_without_the_model_work_goes_by_words_and_says_why(session: Session, project: str, scope: Scope, model: Model | None) -> None:
    kept = remember(session, project, "Safety copy", "Runs at ten.")
    found = WorkMemories(scope, lambda: model).find(project, ASKED)
    assert (found.ids, found.mode, found.reason) == ((), "KEYWORD", "EMBEDDING_DISABLED" if model is None else "MODEL_DIR_MISSING")
    assert fitting_memory_ids(session, project, ASKED, 12, found) == [kept] == fitting_memory_ids(session, project, ASKED, 12)


def test_what_is_lent_counts_for_its_project_and_question_only() -> None:
    found = Related(("m",), "HYBRID")
    with lending("p", "q", found):
        assert related_to("p", "q") == found
        assert related_to("p", "other") == related_to("other", "q") == NOTHING
    assert related_to("p", "q") == NOTHING


def test_the_product_loop_asks_the_finder_before_it_opens_a_database() -> None:
    order: list[str] = []

    class Proof:
        def _session(self) -> Any:
            order.append("database")
            raise RuntimeError("no database here")

    def related(project_id: str, question: str) -> Related:
        order.append(f"{project_id}:{question}")
        return NOTHING

    gateway = P6_19BStateGateway(Proof(), related=related)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError):
        gateway.resolve_project_context("p", query="goal")
    assert order == ["p:goal", "database"]


# --- the general search -----------------------------------------------------------------------------------------------
def test_the_general_search_finds_memories_by_meaning_below_the_chosen_level_only(
        session: Session, project: str, scope: Scope, tmp_path: Path) -> None:
    session.execute(text("UPDATE projects SET classification = 'internal' WHERE id = CAST(:p AS uuid)"), {"p": project})
    wanted = remember(session, project, "Nightly backup", "Runs at ten.")
    foreign = _others(session, project, tmp_path)
    model = Model()
    _read(scope, model)
    knowledge: Any = SimpleNamespace(embedder=model, search=lambda *_a, **_k: {"withheld_documents": 0, "results": []})

    def find(ceiling: str, chosen: str | None) -> dict[str, Any]:
        return text_search.search_text(scope, knowledge, "safety copy", chosen, DataClassification(ceiling))

    here = find("RESTRICTED", project)
    assert wanted in {row["id"] for row in here["memories"]} and {row["by"] for row in here["memories"]} == {"MEANING"}
    assert not {foreign[0], foreign[1]} & {row["id"] for row in here["memories"]}
    assert here["memory_search"] == {"mode": "HYBRID", "reason": None, "indexed": 3, "total": 3}
    everywhere = find("INTERNAL", None)
    assert foreign[1] not in {row["id"] for row in everywhere["memories"]} and "Backup of the board" not in str(everywhere)
    assert everywhere["withheld"]["projects"] >= 1


def test_the_general_search_says_that_it_went_by_words(session: Session, project: str, scope: Scope) -> None:
    kept = remember(session, project, "Safety copy", "Runs at ten.")
    found = text_search.search_text(scope, None, "safety copy", project, DataClassification.RESTRICTED)
    assert [(row["id"], row["by"]) for row in found["memories"]] == [(kept, "WORDS")]
    assert found["memory_search"] == {"mode": "KEYWORD", "reason": "EMBEDDING_DISABLED", "indexed": 0, "total": 0}


# --- reading without a button -----------------------------------------------------------------------------------------
def test_new_and_changed_memories_are_read_without_a_button(session: Session, project: str, scope: Scope) -> None:
    model = Model()
    first = remember(session, project, "Nightly backup", "Runs at ten.")
    _read(scope, model)
    assert project not in unread_projects(session, model.model)
    session.execute(text("UPDATE memory_records SET title = 'Port', content_summary = 'It is 80.' WHERE id = CAST(:i AS uuid)"), {"i": first})
    later = [remember(session, project, f"Backup {number}", "Runs.") for number in range(40)]  # more than one batch
    assert project in unread_projects(session, model.model)
    _read(scope, model)
    asked = ask(model, "socket")
    assert asked is not None and [str(hit.chunk) for hit in _related(session, project, asked)] == [first]
    assert project not in unread_projects(session, model.model) and len(later) == 40


def test_the_reader_leaves_the_database_alone_without_a_model_and_survives_every_failure(scope: Scope) -> None:
    def forbidden() -> AbstractContextManager[Session]:
        raise AssertionError("the database was asked")

    assert MemoryIndexer(forbidden, Model("MODEL_DIR_MISSING")).look_once() is None
    assert MemoryIndexer(forbidden, Model()).look_once() == "AssertionError"


def test_a_model_that_fails_is_reported_and_tried_again_later(session: Session, project: str, scope: Scope) -> None:
    class Failing(Model):
        def embed(self, texts: Any) -> list[tuple[float, ...]]:
            raise ToolError("LOCAL_MODEL_MEMORY_LOW")

    remember(session, project, "Nightly backup", "Runs at ten.")
    assert MemoryIndexer(scope, Failing()).look_once() == "LOCAL_MODEL_MEMORY_LOW"
    assert project in unread_projects(session, "test-related")


def test_one_text_the_model_cannot_read_does_not_hide_the_older_ones(session: Session, project: str, scope: Scope) -> None:
    class Picky(Model):
        def embed(self, texts: Any) -> list[tuple[float, ...]]:
            if any("poison" in item for item in texts):
                raise ToolError("LOCAL_MODEL_FAILED")
            return super().embed(texts)

    older = [remember(session, project, f"Nightly backup {number}", "Runs.") for number in range(3)]
    remember(session, project, "poison", "Runs.")
    model = Picky()
    assert MemoryIndexer(scope, model).look_once() == "LOCAL_MODEL_FAILED"
    read = session.execute(text("SELECT count(*) FROM memory_text_embeddings e JOIN memory_records m ON m.id = e.memory_id "
                                "WHERE m.project_id = CAST(:p AS uuid)"), {"p": project}).scalar_one()
    assert read == len(older) and project in unread_projects(session, model.model)


def test_many_refused_texts_do_not_hide_the_older_ones(session: Session, project: str, scope: Scope) -> None:
    """More of them than one batch, and newer than all others: the reader and the button go on to the older ones."""
    class Refusing(Model):
        def embed(self, texts: Any) -> list[tuple[float, ...]]:
            if any("poison" in item for item in texts):
                raise ToolError(TEXT_REFUSED)
            return super().embed(texts)

    older = [remember(session, project, f"Nightly backup {number}", "Runs.") for number in range(3)]
    newer = [remember(session, project, f"poison {number}", "Runs.") for number in range(2 * BATCH + 6)]
    session.execute(text("UPDATE memory_records SET created_at = created_at - interval '1 day' WHERE id = ANY(CAST(:i AS uuid[]))"), {"i": older})
    assert index_some(scope, project, Refusing())["indexed"] == len(older)
    session.execute(text("DELETE FROM memory_text_embeddings WHERE memory_id = ANY(CAST(:i AS uuid[]))"), {"i": older})
    assert MemoryIndexer(scope, Refusing()).look_once() == TEXT_REFUSED
    assert index_some(scope, project, Refusing()) == {"mode": "HYBRID", "reason": TEXT_REFUSED, "indexed": len(older),
                                                      "total": len(older) + len(newer)}


def test_a_model_that_reads_nothing_is_not_asked_for_every_memory(session: Session, project: str, scope: Scope) -> None:
    asked: list[int] = []

    class Broken(Model):
        def embed(self, texts: Any) -> list[tuple[float, ...]]:
            asked.append(len(texts))
            raise ToolError("LOCAL_MODEL_FAILED")

    for number in range(5 * BATCH):
        remember(session, project, f"Nightly backup {number}", "Runs.")
    assert read_some(scope, project, Broken()) == (0, "LOCAL_MODEL_FAILED")
    assert asked.count(BATCH) == MAX_FAILED_BATCHES < 5


def test_nothing_is_hashed_while_nothing_changes(session: Session, project: str, scope: Scope) -> None:
    """The look every few seconds: a changed text loses its vector (a trigger), so a missing vector says enough."""
    remember(session, project, "Nightly backup", "Runs at ten.")
    model, asked = Model(), []
    _read(scope, model)
    read = model.read

    def note(_c: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        asked.append(statement)

    connection = session.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        _read(scope, model)
    finally:
        event.remove(connection, "before_cursor_execute", note)
    looks = [item for item in asked if "memory_records" in item]
    assert looks and not [item for item in asked if "sha256" in item] and model.read == read


def test_a_project_that_fails_neither_stops_nor_slows_the_others(session: Session, project: str, scope: Scope, tmp_path: Path) -> None:
    class Picky(Model):
        def embed(self, texts: Any) -> list[tuple[float, ...]]:
            if any("poison" in item for item in texts):
                raise ToolError("ENGINE_FAILED")
            return super().embed(texts)

    others = sorted([project, _project(session, tmp_path / "b"), _project(session, tmp_path / "c")])
    for number, item in enumerate(others):
        remember(session, item, "poison" if number == 0 else "Nightly backup", "Runs.")
    model, now = Picky(), [0.0]
    indexer = MemoryIndexer(scope, model, clock=lambda: now[0])
    assert indexer.look_once() == "ENGINE_FAILED"
    assert set(unread_projects(session, model.model)) & set(others) == {others[0]}
    later = remember(session, others[2], "Backup two", "Runs.")
    assert indexer.look_once() is None  # the failing one waits for its own turn; the new memory does not
    assert others[2] not in unread_projects(session, model.model) and later
    now[0] += 1000
    assert indexer.look_once() == "ENGINE_FAILED"
