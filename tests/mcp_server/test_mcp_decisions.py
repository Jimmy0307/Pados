"""What an MCP client learns about a pending approval: that it exists and where it is decided, nothing of its text."""
from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from typing import Any

import pytest

import pados.work_management.decisions as decisions
from pados.config import Settings
from pados.mcp_server.data import ControlData

PROJECT = "11111111-1111-4111-8111-111111111111"
APPROVAL = "99999999-9999-4999-8999-999999999999"
PRIVATE = r"Call C:\Users\owner\client-acme\node.exe https://intranet.example/x with private-argument"


def _row(**change: Any) -> dict[str, Any]:
    return {"id": APPROVAL, "version": 1, "project_id": PROJECT, "project_name": "p", "subject_kind": None,
            "subject_json": None, "request_id": None, "proposal_summary": PRIVATE, "created_at": datetime.now(UTC), "request_title": None,
            "request_body": None, "plan_id": None, "goal_id": None, "task_graph": None,
            "schedule": {"id": "s", "title": PRIVATE, "document_version": None, "closes_at": None}, **change}


def _candidate() -> dict[str, Any]:
    return {"approval_id": APPROVAL, "candidate_id": "c", "loop_id": "l", "verification_status": "VERIFIED",
            "candidate_digest": "0" * 64}


@pytest.mark.parametrize(("row", "candidates", "kind"), [
    (_row(), [], "APPROVAL"), (_row(request_title=PRIVATE), [], "APPROVAL"),
    (_row(request_title=PRIVATE, plan_id="p1"), [], "PLAN"), (_row(), [_candidate()], "RESULT"),
], ids=range(4))
def test_no_approval_shows_its_text(monkeypatch: pytest.MonkeyPatch, row: dict[str, Any],
                                    candidates: list[dict[str, Any]], kind: str) -> None:
    answers = {decisions._APPROVALS: [row], decisions._CANDIDATES: candidates}
    monkeypatch.setattr(decisions, "rows", lambda session, query, values: answers.get(query, []))
    monkeypatch.setattr(decisions, "recovery_items", lambda *_: {"items": [], "open_left_out": {"loops": False, "jobs": False}})
    [item] = ControlData(Settings(), lambda _: contextlib.nullcontext()).decisions(PROJECT)  # type: ignore[arg-type]
    assert (item["kind"], item["id"]) == (kind, f"approval:{APPROVAL}") and item["title"]
    for part in ("acme", "node.exe", "intranet", "private-argument"):
        assert part not in json.dumps(item)


def test_a_task_from_the_phone_is_named_without_its_words(monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps({"remote_intent": {"human_message": PRIVATE, "priority": "HIGH"}})
    draft = {"id": APPROVAL, "project_id": PROJECT, "project_name": "p", "title": PRIVATE, "body": body,
             "created_at": datetime.now(UTC)}
    monkeypatch.setattr(decisions, "rows", lambda _session, query, _values: [draft] if query == decisions.OPEN else [])
    monkeypatch.setattr(decisions, "recovery_items", lambda *_: {"items": [], "open_left_out": {"loops": False, "jobs": False}})
    [item] = ControlData(Settings(), lambda _: contextlib.nullcontext()).decisions(PROJECT)  # type: ignore[arg-type]
    assert item["kind"] == "DRAFT" and item["title"] == "A task sent from a phone needs its kind of work"
    assert "acme" not in json.dumps(item) and "intranet" not in json.dumps(item)
