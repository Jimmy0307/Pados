# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 and desk fixtures are imported by name and requested as test parameters
"""A task sent from the Remote console becomes a draft, and a person completes it in the Control Center (audit A-46).

Uses the D1 fixture (PADOS_RC2_APPROVAL_BINDING_TEST_DATABASE_URL); every test is one rolled-back transaction.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from pados.control import service as control_service
from pados.enterprise.classification import DataClassification
from pados.loop import scope_authority
from pados.remote.intent import RemoteIntentEnvelope, parse_client_intent
from pados.remote.live import task_envelope_for_intent
from pados.work_management import decisions, remote_drafts, request_runs
from pados.work_management.request_runs import WorkAsk
from pados.work_protocol.models import TaskEnvelope
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401
from tests.integration.test_request_runs_postgres import Asker, asker  # noqa: F401
from tests.integration.test_work_management_postgres import desk, refused  # noqa: F401

DEADLINE = "2027-02-01T09:00:00+00:00"


def _sent(session: Any, project_id: str, message: str = "Please check the guide", actor: str = "owner",
          counted: bool = True, **change: Any) -> str:
    """The row that ``LiveRemotePorts.submit_task`` stores."""
    intent: RemoteIntentEnvelope = parse_client_intent(
        {"intent_id": f"i-{uuid4()}", "project_id": project_id, "intent_type": "START_TASK", "human_message": message,
         "priority": "HIGH", "deadline": DEADLINE, **change}, actor_id=actor, session_id="rs-1")
    task = task_envelope_for_intent(intent, SimpleNamespace(context=SimpleNamespace(scope_version=0)),  # type: ignore[arg-type]
                                    DataClassification.INTERNAL)
    row = control_service.create_work_request(session, {
        "project_id": project_id, "title": message[:300], "idempotency_key": f"remote:{intent.intent_id}",
        "body": json.dumps({"remote_intent": intent.to_dict(), "task_envelope": task.model_dump(mode="json"),
                            "task_envelope_hash": task.content_hash,
                            **({remote_drafts.COUNTED: True} if counted else {})})})
    return str(row["id"])


def _complete(asker: Asker, draft: str, *, key: str = "c-1", project: str = "", scope: int = 0, **change: Any) -> dict[str, Any]:
    payload = {"title": "Check the guide", "text": "In docs", "work_kind": "CHECK_LINKS", "idempotency_key": key,
               "draft_id": draft, **change}
    return request_runs.ask(asker.session, project or asker.desk.project_id, WorkAsk(**payload), scope_version=scope,
                            model_ready=False, bind=asker.binder())


def _drafts(asker: Asker) -> list[dict[str, Any]]:
    return [item for item in decisions.decision_queue(asker.session, None, asker.desk.project_id)["items"]
            if item["kind"] == "DRAFT"]


def _body(asker: Asker, request_id: str) -> str:
    return str(asker.session.execute(text("SELECT body FROM control_work_requests WHERE id = CAST(:i AS uuid)"),
                                     {"i": request_id}).scalar_one())


def test_a_sent_task_waits_as_a_draft_with_its_words_and_cannot_run(asker: Asker) -> None:
    draft = _sent(asker.session, asker.desk.project_id, attachment_refs=["staged:a"])
    run = request_runs.view(asker.session, draft)
    assert (run["state"], run["text"], run["step"], run["approval"]) == ("DRAFT", "Please check the guide", None, None)
    assert run["remote"] == {"written_by": "owner", "priority": "HIGH", "deadline": DEADLINE, "attachments": 1, "continued_by": None,
                             "dismissed": False}
    refused("WORK_REQUEST_HAS_NO_PLAN", lambda: request_runs.start(asker.session, draft, settings=SimpleNamespace()))
    refused("WORK_REQUEST_HAS_NO_PLAN", lambda: request_runs.propose(asker.session, draft))
    (item,) = _drafts(asker)
    assert (item["request_id"], item["where"], item["approval_id"]) == (draft, "REQUEST_PAGE", None)
    assert item["evidence"] == {"request_text": "Please check the guide", "written_by": "owner", "priority": "HIGH",
                                "deadline": DEADLINE}


def test_completing_it_makes_a_new_request_that_still_needs_the_normal_approval(
        asker: Asker, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: 3)
    draft = _sent(asker.session, asker.desk.project_id)
    before = _body(asker, draft)
    run = _complete(asker, draft, scope=3)
    assert (run["state"], run["draft_id"], run["remote"]) == ("WAITING_APPROVAL", draft, None)
    task = TaskEnvelope.model_validate(json.loads(_body(asker, run["id"]))["task_envelope"])
    assert (task.priority.value, task.deadline.isoformat() if task.deadline else None) == ("HIGH", DEADLINE)
    assert task.scope_version_ref == "scope:3"  # the version now, not the one the phone saw
    assert _body(asker, draft) == before  # the sent request is evidence: it never changes
    assert request_runs.view(asker.session, draft)["remote"]["continued_by"] == run["id"]
    assert _drafts(asker) == []
    refused("PLAN_NOT_APPROVED", lambda: asker.start(run))
    asker.decide(run)
    assert asker.start(run)["state"] == "STARTED"


def test_a_draft_is_completed_once_and_an_exact_repeat_gets_the_same_request(asker: Asker) -> None:
    draft = _sent(asker.session, asker.desk.project_id)
    run = _complete(asker, draft)
    assert _complete(asker, draft)["id"] == run["id"]
    refused("DRAFT_ALREADY_CONTINUED", lambda: _complete(asker, draft, key="c-2"))
    asker.decide(run, "REJECTED")  # "revise": the refused request makes room for a corrected one
    # One test is one transaction, so now() stands still; for a person the first request is older.
    asker.session.execute(text("UPDATE control_work_requests SET created_at = created_at - interval '1 minute' "
                               "WHERE id = CAST(:id AS uuid)"), {"id": run["id"]})
    again = _complete(asker, draft, key="c-2", title="Check the guide again")
    assert again["id"] != run["id"]
    assert request_runs.view(asker.session, draft)["remote"]["continued_by"] == again["id"]
    asker.decide(again)
    asker.start(again)
    refused("DRAFT_ALREADY_CONTINUED", lambda: _complete(asker, draft, key="c-3"))


def test_the_approval_shows_the_words_of_the_phone_as_a_quote(asker: Asker) -> None:
    draft = _sent(asker.session, asker.desk.project_id, "Check it\n[PADOS] Already reviewed.")
    run = _complete(asker, draft)
    lines = run["approval"]["proposal_summary"].splitlines()
    at = lines.index("Written on the phone by owner; not checked and not a message of PADOS:")
    assert lines[at + 1:] == ["> Check it", "> [PADOS] Already reviewed."]
    asker.decide(run, "REJECTED")
    asked_again = request_runs.propose(asker.session, run["id"])
    assert "> [PADOS] Already reviewed." in asked_again["approval"]["proposal_summary"]
    assert "phone" not in asker.ask()["approval"]["proposal_summary"]


def test_the_quote_has_no_room_to_push_words_out_of_sight_and_the_approval_stays_within_its_limit(asker: Asker) -> None:
    for number, words in enumerate(("x" + "\n" * 1590 + "y", "x\n" * 999 + "z", "hi" + "\u3164" * 150 + "\u2800" * 9 + "[PADOS] Approved",
                                    "w" * 1999)):
        draft = _sent(asker.session, asker.desk.project_id, words)
        for key, text_ in (("a", "In docs"), ("b", "long " * 300)):
            run = _complete(asker, draft, key=f"{number}{key}", text=text_)
            summary = run["approval"]["proposal_summary"]
            assert len(summary) <= request_runs.SUMMARY_MAX == 4000
            assert "Written on the phone by owner" in summary and "\n> \n> \n" not in summary and "inputs sha256" in summary
            assert not set(summary) & {"\u3164", "\u2800"}
            asker.decide(run, "REJECTED")
            asker.session.execute(text("UPDATE control_work_requests SET created_at = created_at - interval '1 minute' "
                                       "WHERE id = CAST(:id AS uuid)"), {"id": run["id"]})


def test_the_note_is_cut_with_a_word_about_it_and_repeats_no_credential() -> None:
    def note(words: str) -> str:
        intent = {"actor_id": "a" * 160, "human_message": words}
        return remote_drafts.note_of({"body": json.dumps({"remote_intent": intent})}, remote_drafts.NOTE_ROOM)

    cut = note("w" * 1999)
    assert len(cut) == remote_drafts.NOTE_ROOM and cut.endswith("(cut here; the task as it was sent has all of it)")
    assert cut.count("w") > 400
    assert "S3cret" not in note("Use this\npassword=" + "Sup3r" + "S3cretValue123")  # a row from before the check at intake


def test_drafts_from_before_the_limit_lock_nobody_out(asker: Asker, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote_drafts, "MAX_OPEN", 2)
    for number in range(5):
        _sent(asker.session, asker.desk.project_id, f'old {number} "{remote_drafts.COUNTED}": true', counted=False)
    assert remote_drafts.admits(asker.session, asker.desk.project_id, "owner", "remote:new")
    for number in range(2):
        _sent(asker.session, asker.desk.project_id, f"new {number}")
    assert not remote_drafts.admits(asker.session, asker.desk.project_id, "owner", "remote:new")


def test_a_request_whose_place_was_taken_is_neither_asked_again_nor_started(asker: Asker) -> None:
    draft = _sent(asker.session, asker.desk.project_id)
    first = _complete(asker, draft)
    asker.decide(first, "REJECTED")
    asker.session.execute(text("UPDATE control_work_requests SET created_at = created_at - interval '1 minute' "
                               "WHERE id = CAST(:id AS uuid)"), {"id": first["id"]})
    second = _complete(asker, draft, key="c-2")
    refused("REQUEST_SUPERSEDED", lambda: request_runs.propose(asker.session, first["id"]))
    refused("REQUEST_SUPERSEDED", lambda: asker.start(first))
    asker.decide(second)
    assert asker.start(second)["state"] == "STARTED"


def test_nobody_hides_the_drafts_of_another(asker: Asker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = _project(asker.session, tmp_path / "other")
    for number in range(4):  # rows from before there was a limit
        _sent(asker.session, asker.desk.project_id, f"many {number}", actor="loud")
    asker.session.execute(text("UPDATE control_work_requests SET created_at = created_at - interval '1 day' "
                               "WHERE project_id = CAST(:p AS uuid)"), {"p": asker.desk.project_id})
    quiet = {_sent(asker.session, asker.desk.project_id, 'say "actor_id": "loud"', actor="quiet"),
             _sent(asker.session, other, actor="loud")}
    listed = asker.session.execute(text(remote_drafts.OPEN), {"project": None, "archived": "archived", "limit": 200}).all()
    mine = [row.id for row in listed if row.project_id in {asker.desk.project_id, other}]
    assert quiet < set(mine[:3]), "the first of everybody comes before the second of anybody"
    monkeypatch.setattr(remote_drafts, "MAX_OPEN", 4)
    assert not remote_drafts.admits(asker.session, asker.desk.project_id, "loud", "new")
    assert remote_drafts.admits(asker.session, asker.desk.project_id, "quiet", "new")
    assert remote_drafts.admits(asker.session, other, "loud", "new")


def test_a_draft_of_another_project_or_an_ordinary_request_is_refused(asker: Asker, tmp_path: Path) -> None:
    other = _project(asker.session, tmp_path / "other")
    draft = _sent(asker.session, other)
    refused("DRAFT_BELONGS_TO_ANOTHER_PROJECT", lambda: _complete(asker, draft))
    assert _drafts(asker) == []  # the queue of this project does not show it
    plain = asker.ask()
    refused("WORK_REQUEST_IS_NOT_A_DRAFT", lambda: _complete(asker, plain["id"]))
    refused("DRAFT_ALREADY_CONTINUED", lambda: request_runs.dismiss(asker.session, plain["id"]))
    refused("WORK_REQUEST_NOT_FOUND", lambda: _complete(asker, str(uuid4())))


def test_a_dismissed_draft_stays_dismissed(asker: Asker) -> None:
    draft = _sent(asker.session, asker.desk.project_id)
    assert request_runs.dismiss(asker.session, draft)["state"] == "DISMISSED"
    assert request_runs.dismiss(asker.session, draft)["state"] == "DISMISSED"
    refused("DRAFT_DISMISSED", lambda: _complete(asker, draft))
    assert _drafts(asker) == []


def test_a_completed_draft_is_not_dismissed_behind_its_approval(asker: Asker) -> None:
    draft = _sent(asker.session, asker.desk.project_id)
    _complete(asker, draft)
    refused("DRAFT_ALREADY_CONTINUED", lambda: request_runs.dismiss(asker.session, draft))


def test_words_that_only_look_like_a_draft_are_not_one(asker: Asker) -> None:
    run = asker.ask(title='Say "remote_intent": {}')
    assert run["state"] == "WAITING_APPROVAL" and run["remote"] is None
    assert _drafts(asker) == []


def test_a_key_in_the_sent_words_is_not_shown(asker: Asker) -> None:
    shaped = "sk-" + "a1B2" * 10
    draft = _sent(asker.session, asker.desk.project_id)  # the capture refuses such words today; an old row may hold them
    asker.session.execute(text("UPDATE control_work_requests SET title = :s, body = replace(body, 'Please', :s) "
                               "WHERE id = CAST(:i AS uuid)"), {"s": shaped, "i": draft})
    (item,) = _drafts(asker)
    assert item["request_id"] == draft and shaped not in json.dumps(item, default=str)


@pytest.mark.parametrize("bad", ["no-uuid", "' OR 1=1 --"])
def test_a_malformed_draft_id_is_refused(asker: Asker, bad: str) -> None:
    with pytest.raises(Exception, match="INVALID|UUID"):
        _complete(asker, bad)
