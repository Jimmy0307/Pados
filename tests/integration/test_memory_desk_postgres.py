# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""The memory page over the sealed memory authority: read, propose, decline, confirm and retire, on PostgreSQL."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError
from pados.memory import service
from pados.memory_desk import changes, reads
from pados.memory_desk.changes import Answer, ConfirmMemory, DecisionProposal, DeclineMemory, NewNote, RetireMemory
from pados.memory_desk.routes import register_memory_routes
from tests.integration.test_memory_search_postgres import remember
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401

ACTOR = "operator:control-token"


@pytest.fixture
def project(session: Session, tmp_path: Path) -> str:
    return _project(session, tmp_path / "ws")


def note(session: Session, project: str, title: str = "備份規則", body: str = "每天晚上十點備份。", **more: Any) -> str:
    return changes.add_note(session, project, NewNote(title=title, text=body, idempotency_key=f"n-{uuid4()}", **more),
                            actor=ACTOR)


def state(session: Session, project: str, memory: str) -> tuple[str, int]:
    found = reads.memory_detail(session, project, memory)["memory"]
    return found["state"], found["version"]


def refused(code: str, call: Any) -> None:
    with pytest.raises(ProductControlError) as caught:
        call()
    assert caught.value.code == code


def confirm(session: Session, project: str, memory: str, version: int = 1, **more: Any) -> None:
    changes.confirm(session, project, memory, ConfirmMemory(version=version, **more), actor=ACTOR)


def test_a_note_is_a_candidate_until_it_is_confirmed(session: Session, project: str) -> None:
    memory = note(session, project)
    assert state(session, project, memory) == ("CANDIDATE", 1)
    row = reads.memory_detail(session, project, memory)
    assert row["memory"]["used_by_workers"] is False and row["memory"]["origin"] == {"type": "HUMAN", "actor": ACTOR}
    confirm(session, project, memory)
    after = reads.memory_detail(session, project, memory)
    assert after["memory"]["state"] == "HUMAN_CONFIRMED" and after["memory"]["used_by_workers"] is True
    assert [event["state"] for event in after["history"]] == ["CANDIDATE", "HUMAN_CONFIRMED"]
    refused("PROMOTION_CONFLICT", lambda: confirm(session, project, memory, 2))
    refused("STALE_CANDIDATE", lambda: confirm(session, project, memory, 1))


def test_the_same_note_twice_is_one_note_and_a_key_is_not_reused(session: Session, project: str, tmp_path: Path) -> None:
    payload = NewNote(title="A", text="B", idempotency_key="same-note-key")
    first = changes.add_note(session, project, payload, actor=ACTOR)
    assert changes.add_note(session, project, payload, actor=ACTOR) == first
    other = _project(session, tmp_path / "other")
    assert changes.add_note(session, other, payload, actor=ACTOR) != first
    refused("IDEMPOTENCY_KEY_CONFLICT", lambda: changes.add_note(
        session, project, NewNote(title="A", text="C", idempotency_key="same-note-key"), actor=ACTOR))


def test_a_replacement_retires_the_old_text_only_when_confirmed(session: Session, project: str) -> None:
    old = remember(session, project, "Port", "The port is 8088.")
    new = note(session, project, "Port", "The port is 9000.", replaces=old)
    assert state(session, project, old)[0] == "HUMAN_CONFIRMED"
    detail = reads.memory_detail(session, project, new)["memory"]
    assert detail["replaces"]["id"] == old and detail["replaces"]["version"] == 2
    refused("STALE_SUPERSEDED_MEMORY", lambda: confirm(session, project, new, replaced_version=1))
    session.expire_all()
    confirm(session, project, new, replaced_version=2)
    assert state(session, project, old)[0] == "SUPERSEDED" and state(session, project, new)[0] == "HUMAN_CONFIRMED"


def test_a_replacement_needs_a_memory_in_force_of_the_same_project(session: Session, project: str,
                                                                  tmp_path: Path) -> None:
    foreign = remember(session, _project(session, tmp_path / "other"), "X", "Y")
    refused("MEMORY_NOT_FOUND", lambda: note(session, project, replaces=foreign))
    candidate = note(session, project)
    refused("MEMORY_NOT_IN_FORCE", lambda: note(session, project, replaces=candidate))


def test_retire_and_decline(session: Session, project: str) -> None:
    memory = note(session, project)
    refused("MEMORY_NOT_IN_FORCE", lambda: changes.retire(session, project, memory, RetireMemory(version=1)))
    changes.decline(session, project, memory, DeclineMemory(version=1, reason="not true"), actor=ACTOR)
    assert state(session, project, memory) == ("REJECTED", 2)
    kept = remember(session, project, "Rule", "In force.")
    refused("STALE_CANDIDATE", lambda: changes.retire(session, project, kept, RetireMemory(version=1)))
    changes.retire(session, project, kept, RetireMemory(version=2))
    assert state(session, project, kept) == ("SUPERSEDED", 3)


def test_another_project_sees_and_changes_nothing(session: Session, project: str, tmp_path: Path) -> None:
    other = _project(session, tmp_path / "other")
    memory = remember(session, project, "Rule", "In force.")
    refused("MEMORY_NOT_FOUND", lambda: reads.memory_detail(session, other, memory))
    refused("MEMORY_NOT_FOUND", lambda: changes.retire(session, other, memory, RetireMemory(version=2)))
    refused("MEMORY_NOT_FOUND", lambda: confirm(session, other, memory, 2))
    refused("MEMORY_NOT_FOUND", lambda: changes.decline(session, other, memory, DeclineMemory(version=2, reason="x"),
                                                        actor=ACTOR))
    assert reads.list_memories(session, other, reads.Filter())["memories"] == []


def test_a_decision_is_proposed_and_answered_through_the_ledger(session: Session, project: str) -> None:
    payload = DecisionProposal(question="用哪個資料庫？", decision="PostgreSQL", reason="已經在用")
    decision = changes.propose_decision(session, project, payload)
    assert changes.propose_decision(session, project, payload) == decision  # an open proposal is not repeated
    listed, = reads.list_memories(session, project, reads.Filter())["memories"]
    assert listed["decision"] == {"id": decision, "status": "PROPOSED", "open": True}
    refused("MEMORY_IS_A_DECISION", lambda: confirm(session, project, listed["id"]))
    refused("MEMORY_IS_A_DECISION", lambda: changes.decline(
        session, project, listed["id"], DeclineMemory(version=1, reason="x"), actor=ACTOR))
    changes.answer_decision(session, project, decision, Answer(approve=True, reason="同意"), actor=ACTOR)
    shown = {row["state"]: row for row in reads.list_memories(session, project, reads.Filter())["memories"]}
    assert set(shown) == {"HUMAN_CONFIRMED", "REJECTED"}  # the answer is in force; the proposal's own text is not
    assert shown["HUMAN_CONFIRMED"]["decision"]["status"] == "APPROVED"
    refused("DECISION_ALREADY_ANSWERED", lambda: changes.answer_decision(
        session, project, decision, Answer(approve=False, reason="late"), actor=ACTOR))


def test_a_declined_decision_leaves_nothing_to_confirm(session: Session, project: str, tmp_path: Path) -> None:
    decision = changes.propose_decision(session, project, DecisionProposal(question="Q", decision="D", reason="R"))
    other = _project(session, tmp_path / "other")
    refused("DECISION_NOT_FOUND", lambda: changes.answer_decision(
        session, other, decision, Answer(approve=True, reason="r"), actor=ACTOR))
    changes.answer_decision(session, project, decision, Answer(approve=False, reason="no"), actor=ACTOR)
    assert {row["state"] for row in reads.list_memories(session, project, reads.Filter())["memories"]} == {"REJECTED"}


def test_filters_paging_and_search(session: Session, project: str) -> None:
    kept = remember(session, project, "備份規則", "每天備份資料庫。")
    draft = note(session, project, "草稿", "可能改用雲端備份。")
    page = reads.list_memories(session, project, reads.Filter(limit=1))
    assert page["total"] == 2 and len(page["memories"]) == 1 and page["counts"] == {"CANDIDATE": 1, "HUMAN_CONFIRMED": 1}
    only = reads.list_memories(session, project, reads.Filter(state="CANDIDATE"))
    assert [row["id"] for row in only["memories"]] == [draft]
    searched = reads.list_memories(session, project, reads.Filter(query="備份", state="HUMAN_CONFIRMED"))
    assert [row["id"] for row in searched["memories"]] == [kept] and searched["total"] == 1


def test_reading_marks_a_changed_source_and_shows_the_evidence(session: Session, project: str, tmp_path: Path) -> None:
    source = tmp_path / "ws" / "guide.md"
    source.write_bytes(b"v1")
    service.register_artifact(session, project_id=project, path=source, artifact_type="report")
    row, = reads.list_memories(session, project, reads.Filter())["memories"]
    assert row["freshness"] == "CURRENT"
    assert reads.memory_detail(session, project, row["id"])["source_state"] == "UNCHANGED"
    source.write_bytes(b"v2")
    assert reads.list_memories(session, project, reads.Filter())["memories"][0]["freshness"] == "STALE"
    detail = reads.memory_detail(session, project, row["id"])
    assert detail["source_state"] == "CHANGED" and detail["evidence"]["source"].startswith("artifact:")


def test_a_check_reports_what_it_could_not_compare(session: Session, project: str, tmp_path: Path) -> None:
    source = tmp_path / "ws" / "guide.md"
    source.write_bytes(b"v1")
    service.register_artifact(session, project_id=project, path=source, artifact_type="report")
    remember(session, project, "Web", "From a page.", source_uri="https://example.invalid/", source_hash="0" * 64)
    source.unlink()
    assert changes.check(session, project) == {"compared": 1, "not_checked": 1, "marked_stale": 1}
    assert session.execute(text("SELECT count(*) FROM memory_records WHERE project_id = CAST(:p AS uuid)"),
                           {"p": project}).scalar_one() == 2


@pytest.mark.parametrize("body", ["password=" + "hunter2hunter2", "a\x00b", "a\u202eb"])
def test_a_note_with_a_secret_or_control_characters_is_refused(session: Session, project: str, body: str) -> None:
    with pytest.raises(ProductControlError):
        note(session, project, "T", body)
    with pytest.raises(ProductControlError):
        note(session, project, body, "T")


# --- routes -------------------------------------------------------------------------------------------------------

@pytest.fixture
def client(session: Session) -> TestClient:
    app = FastAPI()

    @contextmanager
    def shared(_settings: Any) -> Iterator[Session]:
        with session.begin_nested():
            yield session

    register_memory_routes(app, SimpleNamespace(), control_auth=Depends(lambda: None), session_scope=shared)
    return TestClient(app)


class Related:
    """A model for which a word of one list means the same as any other word of that list."""

    model, minimum_similarity = "test-related", 0.5
    groups = (("backup", "safety copy"), ("port", "socket"))

    def __init__(self, reason: str | None = None) -> None:
        self.reason, self.read = reason, 0

    def unavailable(self) -> str | None:
        return self.reason

    def embed(self, texts: Any) -> list[tuple[float, ...]]:
        self.read += len(texts)
        known = [[any(word in text.lower() for word in group) for group in self.groups] for text in texts]
        return [(*(float(hit) for hit in hits), float(not any(hits))) for hits in known]

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self.embed([text])[0]


def _desk(session: Session, embedder: Related | None) -> TestClient:
    app = FastAPI()

    @contextmanager
    def shared(_settings: Any) -> Iterator[Session]:
        with session.begin_nested():
            yield session

    register_memory_routes(app, SimpleNamespace(), control_auth=Depends(lambda: None), session_scope=shared,
                           knowledge=SimpleNamespace(embedder=embedder) if embedder else None)
    return TestClient(app)


def test_a_memory_is_found_by_its_meaning(session: Session, project: str, tmp_path: Path) -> None:
    wanted = remember(session, project, "Nightly backup", "Runs at ten.")
    remember(session, project, "Lunch", "At noon.")
    foreign = _project(session, tmp_path / "other")
    remember(session, foreign, "Backup of the other project", "Runs at one.")
    model, root = Related(), f"/control/projects/{project}/memory"
    client = _desk(session, model)

    def find(query: str) -> tuple[list[str], dict[str, Any]]:
        answer = client.get(root, params={"q": query}).json()
        return [row["id"] for row in answer["memories"]], answer["search"]

    assert find("safety copy") == ([], {"mode": "KEYWORD", "reason": None, "indexed": 0, "total": 2})
    assert client.post(f"{root}/index").json()["search"] == {"mode": "HYBRID", "reason": None, "indexed": 2, "total": 2}
    assert find("safety copy") == ([wanted], {"mode": "HYBRID", "reason": None, "indexed": 2, "total": 2})
    read = model.read
    client.post(f"{root}/index")
    assert model.read == read, "a text is read once"
    session.execute(text("UPDATE memory_records SET content_summary = 'changed' WHERE id = CAST(:i AS uuid)"), {"i": wanted})
    assert find("safety copy")[0] == [], "a vector of an older text is not used"


def _vectors(session: Session, memory: str) -> int:
    return int(session.execute(text("SELECT count(*) FROM memory_text_embeddings WHERE memory_id = CAST(:i AS uuid)"),
                               {"i": memory}).scalar_one())


@pytest.mark.parametrize("change", [
    "UPDATE memory_records SET content_summary = '[REDACTED]' WHERE id = CAST(:i AS uuid)",
    "UPDATE memory_records SET title = '[REDACTED]' WHERE id = CAST(:i AS uuid)",
    "DELETE FROM memory_records WHERE id = CAST(:i AS uuid)"])
def test_a_redacted_or_deleted_memory_leaves_no_vector(session: Session, project: str, change: str) -> None:
    memory, kept = remember(session, project, "Nightly backup", "Runs at ten."), remember(session, project, "Lunch", "Noon.")
    client = _desk(session, Related())
    client.post(f"/control/projects/{project}/memory/index")
    session.execute(text("UPDATE memory_records SET updated_at = now(), title = title WHERE project_id = CAST(:p AS uuid)"),
                    {"p": project})
    assert (_vectors(session, memory), _vectors(session, kept)) == (1, 1), "only a change of the text matters"
    session.execute(text("ALTER TABLE memory_authority_events DISABLE TRIGGER USER"))  # rolled back; history is append-only
    session.execute(text(change), {"i": memory})
    assert (_vectors(session, memory), _vectors(session, kept)) == (0, 1)


def test_a_redacted_memory_keeps_no_number_made_from_its_old_text(session: Session, project: str) -> None:
    """``memory_records.embedding`` holds three bytes of the SHA-256 of title and text; nothing reads it."""
    memory = remember(session, project, "Nightly backup", "Runs at ten.")

    def stored() -> Any:
        return session.execute(text("SELECT embedding::text FROM memory_records WHERE id = CAST(:i AS uuid)"), {"i": memory}).scalar()

    session.execute(text("UPDATE memory_records SET updated_at = now() WHERE id = CAST(:i AS uuid)"), {"i": memory})
    assert stored() is not None
    session.execute(text("UPDATE memory_records SET content_summary = '[REDACTED]' WHERE id = CAST(:i AS uuid)"), {"i": memory})
    assert stored() is None


def test_a_memory_redacted_while_the_model_reads_gets_no_vector(session: Session, project: str) -> None:
    memory = remember(session, project, "Nightly backup", "Runs at ten.")

    class Slow(Related):
        def embed(self, texts: Any) -> list[tuple[float, ...]]:
            session.execute(text("UPDATE memory_records SET content_summary = '[REDACTED]' WHERE id = CAST(:i AS uuid)"),
                            {"i": memory})
            return super().embed(texts)

    _desk(session, Slow()).post(f"/control/projects/{project}/memory/index")
    assert _vectors(session, memory) == 0


def test_without_the_model_the_words_are_searched_and_the_reason_is_given(session: Session, project: str) -> None:
    kept = remember(session, project, "Nightly backup", "Runs at ten.")
    root = f"/control/projects/{project}/memory"
    for embedder, reason in ((Related("MODEL_FILE_MISSING"), "MODEL_FILE_MISSING"), (None, "EMBEDDING_DISABLED")):
        client = _desk(session, embedder)
        answer = client.get(root, params={"q": "nightly"}).json()
        assert [row["id"] for row in answer["memories"]] == [kept]
        assert (answer["search"]["mode"], answer["search"]["reason"]) == ("KEYWORD", reason)
        assert client.post(f"{root}/index").json()["search"]["reason"] == reason


def test_the_page_over_http(client: TestClient, project: str) -> None:
    root = f"/control/projects/{project}/memory"
    made = client.post(f"{root}/notes", json={"title": "備份", "text": "每天備份。", "idempotency_key": "http-note-1"}).json()
    listed = client.get(root, params={"q": "備份", "state": "CANDIDATE"}).json()
    assert [row["id"] for row in listed["memories"]] == [made["memory_id"]]
    assert listed["memories"][0]["origin"]["actor"] == "operator:session"  # no control token in this request
    one = f"{root}/{made['memory_id']}"
    assert client.post(f"{one}/confirm", json={"version": 1}, headers={"X-PADOS-Control-Token": "t"}).status_code == 200
    assert client.get(one).json()["history"][1]["actor_id"] == "operator:control-token"
    assert client.post(f"{one}/decline", json={"version": 2, "reason": "x"}).json()["detail"] == "REJECTION_CONFLICT"
    assert client.post(f"{one}/retire", json={"version": 2}).status_code == 200
    decision = client.post(f"{root}/decisions", json={"question": "Q", "decision": "D", "reason": "R"}).json()["decision_id"]
    assert client.post(f"{root}/decisions/{decision}/answer", json={"approve": True, "reason": "ok"}).status_code == 200
    assert client.post(f"{root}/check").json()["check"]["marked_stale"] == 0
    assert client.get(f"{root}/results").json()["results"] == []
    assert client.post(f"{root}/results/unknown/propose").status_code == 404


def test_bad_requests_are_refused(client: TestClient, project: str) -> None:
    root = f"/control/projects/{project}/memory"
    assert client.get(f"{root}/not-an-id").status_code == 422
    assert client.get(root, params={"state": "TRUTH"}).status_code == 422
    assert client.get(f"{root}/{uuid4()}").status_code == 404
    body = {"title": "T", "text": "x", "idempotency_key": "http-note-2"}
    assert client.post(f"{root}/notes", json={**body, "state": "HUMAN_CONFIRMED"}).status_code == 422
