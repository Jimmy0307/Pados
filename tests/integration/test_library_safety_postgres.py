# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""What must hold while other things happen: a clean-up next to new references, two processes, and equal imports at once."""
from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pados.corpus.associations import lock_content
from pados.enterprise.classification import DataClassification
from pados.project_knowledge import jobs, originals, versions
from pados.project_knowledge import service as service_module
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.service import KnowledgeService
from pados.project_knowledge.versions import OldVersions
from tests.integration.project_knowledge_support import add, new_project, service, start
from tests.integration.test_sec9_model_call_outside_transaction_postgres import engine  # noqa: F401 - fixture

LEVEL = DataClassification
OLD = OldVersions()


def _run(engine: Engine, sql: str, **values: Any) -> Any:
    with engine.begin() as connection:
        result = connection.execute(text(sql), values)
        return result.scalar() if result.returns_rows else None


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def _versions(knowledge: KnowledgeService, project: str, *bodies: str) -> str:
    document = str(add(knowledge, project, f"{bodies[0][:20]}.md", bodies[0])["document_id"])
    for body in bodies[1:]:
        assert add(knowledge, project, "next.md", body, target=document)["status"] == "SUCCEEDED"
    return document


def _note(engine: Engine, project: str, body: str) -> str:
    return str(_run(engine, "INSERT INTO chat_conversations(project_id, title) VALUES (CAST(:p AS uuid), :t) RETURNING id",
                    p=project, t=body))


def _until(check: Callable[[], object], seconds: float = 15) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(0.02)


def _in_thread(call: Callable[[], object]) -> tuple[threading.Thread, list[object]]:
    """The result of the call, or the code it was refused with."""
    outcome: list[object] = []

    def work() -> None:
        try:
            outcome.append(call())
        except KnowledgeError as exc:
            outcome.append(exc.code)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread, outcome


@contextmanager
def _content_locked(engine: Engine, body: str) -> Iterator[Session]:
    with Session(engine) as holder:
        lock_content(holder, _digest(body))
        try:
            yield holder
        finally:
            holder.rollback()


def _waiting(engine: Engine) -> bool:
    return bool(_run(engine, "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                             "WHERE l.locktype = 'advisory' AND NOT l.granted AND a.datname = current_database()"))


def _remove(knowledge: KnowledgeService, project: str) -> object:
    seen = knowledge.library.old_versions(project, OLD)
    return knowledge.library.remove_old_versions(project, OLD, confirmation=seen["confirmation"], actor="tester")


# --- a clean-up next to new references ------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["digest", "version"])
def test_a_reference_written_while_the_removal_waits_keeps_the_version(engine: Engine, tmp_path: Path, kind: str) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    first = f"window {uuid4()}"
    document = _versions(knowledge, project, first, f"{first} later")
    seen = knowledge.library.old_versions(project, OLD)
    assert len(seen["removes"]) == 1
    with _content_locked(engine, first):
        thread, outcome = _in_thread(lambda: knowledge.library.remove_old_versions(
            project, OLD, confirmation=seen["confirmation"], actor="tester"))
        _until(lambda: _waiting(engine))
        conversation = _note(engine, project, _digest(first) if kind == "digest" else "answer")
        if kind == "version":
            _run(engine, "INSERT INTO chat_messages(conversation_id, seq, role, state, content, context, finished_at) VALUES "
                         "(CAST(:c AS uuid), 1, 'user', 'COMPLETE', 'x', "
                         "jsonb_build_object('document_id', CAST(:d AS text), 'version', 1), now())",
                 c=conversation, d=document)
    thread.join(30)
    assert outcome == ["KNOWLEDGE_PREVIEW_STALE"]
    assert knowledge.document(project, document)["version_count"] == 2


def test_a_removal_does_not_wait_for_ever(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(versions, "LOCK_SECONDS", 1, raising=False)
    knowledge, project = service(engine, tmp_path), new_project(engine)
    first = f"held {uuid4()}"
    document = _versions(knowledge, project, first, f"{first} later")
    with _content_locked(engine, first):
        thread, outcome = _in_thread(lambda: _remove(knowledge, project))
        thread.join(10)
        assert outcome == ["KNOWLEDGE_DOCUMENT_BUSY"]
    assert knowledge.document(project, document)["version_count"] == 2


def test_the_clean_up_goes_past_versions_that_stay(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(versions, "MAX_ONE_CLEANUP", 2)
    monkeypatch.setattr(versions, "LOOK_AT", 2, raising=False)
    knowledge, project = service(engine, tmp_path), new_project(engine)
    bodies = [f"text {number} {uuid4()}" for number in range(8)]
    document = _versions(knowledge, project, *bodies)
    for body in bodies[:4]:
        _note(engine, project, _digest(body))
    seen = knowledge.library.old_versions(project, OLD)
    assert [item["version"] for item in seen["removes"]] == [5, 6] and seen["more"]
    assert _remove(knowledge, project) == {"versions": 2, "documents": 1}
    seen = knowledge.library.old_versions(project, OLD)
    assert [item["version"] for item in seen["removes"]] == [7] and not seen["more"]
    assert _remove(knowledge, project) == {"versions": 1, "documents": 1}
    assert {item["ordinal"] for item in knowledge.document(project, document)["versions"]} == {1, 2, 3, 4, 8}


# --- what one project learns about another, and what the other one keeps -----------------------------------------------------
def test_a_digest_in_another_project_is_not_told_and_that_project_loses_nothing(engine: Engine, tmp_path: Path) -> None:
    knowledge, one, two = service(engine, tmp_path), new_project(engine), new_project(engine)
    for project in (one, two):
        knowledge.library.keep_originals(project, True, actor="tester")
    word = f"shared{uuid4().hex[:8]}"
    shared = f"{word} text of both"
    _versions(knowledge, one, shared, f"{word} later one")
    theirs = _versions(knowledge, two, shared, f"{word} later two")
    before = knowledge.library.old_versions(one, OLD)
    conversation = _note(engine, two, f"report {_digest(shared)}")
    _run(engine, "INSERT INTO chat_messages(conversation_id, seq, role, state, content, finished_at) VALUES "
                 "(CAST(:c AS uuid), 1, 'user', 'COMPLETE', :b, now())", c=conversation, b=_digest(shared))
    _run(engine, "INSERT INTO audit_events(entity_type, entity_id, event_type, actor, after_state) VALUES ('x', gen_random_uuid(), 'x', 'x', "
                 "jsonb_build_object('sha256', CAST(:h AS text)))", h=_digest(shared))
    after = knowledge.library.old_versions(one, OLD)
    assert after == before and after["kept_named"] == [] and len(after["removes"]) == 1

    assert _remove(knowledge, one) == {"versions": 1, "documents": 1}
    assert knowledge.library.original(two, theirs, 1)[3] == shared.encode()
    assert knowledge.unit(two, theirs, 1, 1)["text"] == shared
    assert {hit["version"] for hit in knowledge.search(two, word, ceiling=LEVEL.RESTRICTED, limit=9)["results"]} == {2}
    kept = knowledge.library.old_versions(two, OLD)
    assert kept["removes"] == [] and [item["version"] for item in kept["kept_named"]] == [1]


def test_records_below_a_project_and_exact_names_anywhere_keep_a_version(engine: Engine, tmp_path: Path) -> None:
    """A digest counts through the parents of a row; an evidence id or document@version names one project's version only."""
    knowledge, project, other = service(engine, tmp_path), new_project(engine), new_project(engine)
    mark = uuid4()
    by_digest = _versions(knowledge, project, f"one {mark}", f"one later {mark}")
    by_version = _versions(knowledge, project, f"two {mark}", f"two later {mark}")
    conversation = _note(engine, project, "own")
    _run(engine, "INSERT INTO chat_messages(conversation_id, seq, role, state, content, finished_at) VALUES "
                 "(CAST(:c AS uuid), 1, 'user', 'COMPLETE', :b, now())", c=conversation, b=_digest(f"one {mark}"))
    _run(engine, "INSERT INTO chat_messages(conversation_id, seq, role, state, content, context, finished_at) VALUES "
                 "(CAST(:c AS uuid), 1, 'user', 'COMPLETE', 'x', "
                 "jsonb_build_object('document_id', CAST(:d AS text), 'version', 1), now())",
         c=_note(engine, other, "foreign"), d=by_version)
    seen = knowledge.library.old_versions(project, OLD)
    assert seen["removes"] == [] and {item["document_id"] for item in seen["kept_named"]} == {by_digest, by_version}


# --- two processes ----------------------------------------------------------------------------------------------------------
@pytest.fixture
def quick_heartbeat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "STALE_SECONDS", 1)
    monkeypatch.setattr(service_module, "HEARTBEAT_SECONDS", 0.2, raising=False)


@contextmanager
def _busy_process(engine: Engine, folder: Path, project: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[KnowledgeService, list[str]]]:
    """A service whose two workers are held, with two more jobs in its queue."""
    owner, release = service(engine, folder), threading.Event()
    real = owner._attempt

    def held(where: UUID, identity: UUID) -> KnowledgeError | None:
        release.wait(60)
        return real(where, identity)

    monkeypatch.setattr(owner, "_attempt", held)
    identities = [str(start(owner, project, f"n{number}.md", f"text {number} {uuid4()}")["id"]) for number in range(4)]
    try:
        yield owner, identities
    finally:
        release.set()
        owner.close()


@pytest.mark.usefixtures("quick_heartbeat")
def test_another_process_does_not_interrupt_jobs_that_wait_or_run(engine: Engine, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """The server and ``pados knowledge import-folder`` at the same time, in both directions."""
    project = new_project(engine)
    with (_busy_process(engine, tmp_path, project, monkeypatch) as (server, of_server),
          _busy_process(engine, tmp_path, project, monkeypatch) as (terminal, of_terminal)):
        time.sleep(2)
        for asking in (server, terminal):
            asking.jobs(project)
            states = {item: asking.job(project, item)["status"] for item in (*of_server, *of_terminal)}
            assert set(states.values()) <= {"QUEUED", "RUNNING"}, states
    assert {server.job(project, item)["status"] for item in (*of_server, *of_terminal)} == {"SUCCEEDED"}


@pytest.mark.usefixtures("quick_heartbeat")
def test_jobs_of_a_process_that_ended_are_reported(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    with Session(engine) as session:
        identity = jobs.insert(session, UUID(project), jobs.NewJob("REINDEX", "gone"))
        session.commit()
    time.sleep(1.5)
    assert knowledge.job(project, str(identity))["error_code"] == "KNOWLEDGE_INTERRUPTED"


# --- the level of a changed file, and equal imports at once -------------------------------------------------------------------
def test_a_stricter_level_for_a_changed_file_is_a_question_not_ignored(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    place = {"folder": "F", "path": "n.md"}
    document = add(knowledge, project, "n.md", f"one {uuid4()}", classification=LEVEL.INTERNAL, **place)["document_id"]
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_CLASSIFICATION_CONFLICT"):
        start(knowledge, project, "n.md", f"two {uuid4()}", classification=LEVEL.RESTRICTED, **place)
    assert knowledge.document(project, document)["version_count"] == 1
    knowledge.classify(project, document, LEVEL.RESTRICTED, actor="tester", may_lower=False)
    for level in (LEVEL.RESTRICTED, LEVEL.INTERNAL, None):  # not stricter than the document: it keeps its level
        assert add(knowledge, project, "n.md", f"more {uuid4()}", classification=level, **place)["status"] == "SUCCEEDED"
    assert knowledge.document(project, document)["classification"] == "RESTRICTED"


def test_the_same_new_path_imported_twice_is_one_document(engine: Engine, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    project, bodies = new_project(engine), [f"race {number} {uuid4()}" for number in range(3)]
    knowledge = service(engine, tmp_path)
    release, real = threading.Event(), knowledge._attempt
    monkeypatch.setattr(knowledge, "_attempt", lambda *values: (release.wait(30), real(*values))[1])
    levels = (LEVEL.INTERNAL, LEVEL.INTERNAL, None)
    begun = [start(knowledge, project, "q.md", body, folder="F", path="q.md", classification=level)
             for body, level in zip(bodies, levels, strict=True)]
    release.set()
    knowledge.close()
    done = [knowledge.job(project, item["id"]) for item in begun]
    assert {item["status"] for item in done} == {"SUCCEEDED"}
    assert sorted(item["outcome"] for item in done) == ["NEW_DOCUMENT", "NEW_VERSION", "NEW_VERSION"]
    assert knowledge.list_documents(project, archived=False, limit=9, offset=0)["total"] == 1
    assert knowledge.document(project, done[0]["document_id"])["version_count"] == 3


def test_the_stricter_of_two_equal_imports_is_not_lowered_in_silence(engine: Engine, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    project, knowledge = new_project(engine), service(engine, tmp_path)
    monkeypatch.setattr(service_module, "WORKERS", 1)  # in the order they were sent
    release, real = threading.Event(), knowledge._attempt
    monkeypatch.setattr(knowledge, "_attempt", lambda *values: (release.wait(30), real(*values))[1])
    begun = [start(knowledge, project, "q.md", f"{level} {uuid4()}", folder="F", path="q.md", classification=level)
             for level in (LEVEL.INTERNAL, LEVEL.RESTRICTED)]
    release.set()
    knowledge.close()
    done = [knowledge.job(project, item["id"]) for item in begun]
    assert [item["error_code"] for item in done] == [None, "KNOWLEDGE_CLASSIFICATION_CONFLICT"]


def test_two_imports_at_once_do_not_pass_the_limit_of_kept_files(engine: Engine, tmp_path: Path) -> None:
    knowledge, project = service(engine, tmp_path), new_project(engine)
    data = [uuid4().hex[:16].encode() for _ in "ab"]
    documents = [UUID(add(knowledge, project, f"{name}.md", body)["document_id"]) for name, body in zip("ab", data, strict=True)]
    knowledge.library.keep_originals(project, True, actor="tester")

    def keep(session: Session, number: int) -> str | None:
        return originals.keep(session, UUID(project), documents[number], hashlib.sha256(data[number]).hexdigest(),
                              data[number], actor="tester", limit=20)

    def second() -> object:
        with Session(engine) as other:
            found = keep(other, 1)
            other.commit()
            return found

    with Session(engine) as session:
        assert keep(session, 0) is None
        thread, outcome = _in_thread(second)
        thread.join(1)
        session.commit()
    thread.join(20)
    assert outcome == [originals.NOT_KEPT_BUDGET]
    assert knowledge.library.originals(project)["bytes"] == 16
