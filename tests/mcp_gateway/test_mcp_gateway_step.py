"""An approval allows one call, exactly as shown, once."""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from mcp_gateway_support import PROJECT, PYTHON, SERVER, register

import pados.mcp_gateway.run as run_module
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.mcp_gateway.connect import discover
from pados.mcp_gateway.run import Gateway
from pados.mcp_server.data import ProjectFacts

APPROVAL = "99999999-9999-4999-8999-999999999999"
ANSWER = {"content": [{"type": "text", "text": "42"}], "structured": {"sum": 42}, "is_error": False}


@dataclass
class Desk:
    """The Control Center's side, without a database."""

    gateway: Gateway
    approval: dict[str, Any] = field(default_factory=dict)
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    answer: dict[str, Any] = field(default_factory=lambda: dict(ANSWER))
    project: ProjectFacts = ProjectFacts(PROJECT, "P", "ACTIVE", DataClassification.INTERNAL)
    fail_events: bool = False

    def propose(self, **arguments: Any) -> str:
        stored = self.gateway.propose("fake", "add", project_id=PROJECT, arguments=arguments or {"a": 2, "b": 40})
        return stored.step.step_id

    def approve(self, status: str = "APPROVED") -> None:
        self.approval.update(status=status, decided_at=datetime.now(UTC))


@contextmanager
def _no_session(_: Settings) -> Iterator[None]:
    yield None


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    def call(entry: Any, tool: Any, arguments: Any, timeout: float) -> dict[str, Any]:
        found.calls.append(dict(arguments))
        return found.answer

    def create(session: Any, payload: dict[str, Any]) -> dict[str, Any]:
        found.approval = {**payload, "id": APPROVAL, "status": "PENDING", "decided_at": None}
        return found.approval

    def event(session: Any, project_id: str, kind: str, payload: dict[str, Any]) -> None:
        if found.fail_events:
            raise RuntimeError("no database")
        found.events.append((kind, payload))

    found = Desk(Gateway(Settings(), tmp_path / "ext", scope=_no_session, call=call))  # type: ignore[arg-type]
    monkeypatch.setattr(run_module, "create_approval", create)
    monkeypatch.setattr(run_module, "get_approval", lambda session, approval_id: found.approval)
    monkeypatch.setattr(run_module, "append_sync_event", event)
    monkeypatch.setattr(run_module.ControlData, "projects", lambda self, ids: [found.project])
    register(found.gateway.servers)
    tool = discover(found.gateway.servers, "fake").tool("add")
    assert tool is not None
    found.gateway.servers.approve_tool("fake", "add", tool.digest)
    return found


def refused(call: Any, *args: Any, **kwargs: Any) -> str:
    with pytest.raises(ExtensionError) as caught:
        call(*args, **kwargs)
    return caught.value.code


def test_nothing_is_called_before_a_person_approved(desk: Desk) -> None:
    step = desk.propose()
    assert '"a": 2' in desk.approval["proposal_summary"] and "INTERNAL" in desk.approval["proposal_summary"]
    assert refused(desk.gateway.run, step) == "MCP_STEP_WAITS_FOR_APPROVAL"
    desk.approve("REJECTED")
    assert refused(desk.gateway.run, step) == "MCP_STEP_NOT_APPROVED"
    assert desk.calls == [] and desk.events == []


def test_an_approved_step_runs_once_with_receipts(desk: Desk) -> None:
    step = desk.propose()
    desk.approve()
    outcome = desk.gateway.run(step)
    assert (outcome.status, outcome.code) == ("COMPLETED", None)
    assert outcome.result is not None and outcome.result["structured"] == {"sum": 42} and outcome.result["untrusted"]
    assert refused(desk.gateway.run, step) == "MCP_STEP_ALREADY_USED"
    assert desk.calls == [{"a": 2, "b": 40}]
    assert [kind for kind, _ in desk.events] == ["MCP_STEP_STARTED", "MCP_STEP_COMPLETED"]
    assert "40" not in str(desk.events[0][1].get("arguments", ""))
    work = desk.gateway._work
    receipt = desk.events[1][1]["receipt_sha256"]
    stored = json.loads((work / "objects" / receipt[:2] / receipt[2:4] / receipt).read_text(encoding="ascii"))
    assert stored["receipt"]["semantic_authority"] == "NONE"
    assert (work / "mcp-approvals-used.jsonl").stat().st_size
    tool = desk.gateway.servers.get("fake").tool("add")
    assert tool is not None and tool.validated_digest == tool.digest


def test_the_used_approval_is_remembered_even_if_the_step_file_is_reset(desk: Desk) -> None:
    step = desk.propose()
    desk.approve()
    desk.gateway.run(step)
    desk.gateway.steps.move(step, ("COMPLETED",), lambda item: item.model_copy(update={"status": "PROPOSED"}))
    outcome = desk.gateway.run(step)
    assert outcome.status == "FAILED" and len(desk.calls) == 1


@pytest.mark.parametrize(("change", "code"), [
    ({"proposal_hash": "0" * 64}, "MCP_STEP_APPROVAL_MISMATCH"),
    ({"project_id": "22222222-2222-4222-8222-222222222222"}, "MCP_STEP_APPROVAL_MISMATCH"),
    ({"decided_at": datetime.now(UTC) - timedelta(days=30)}, "MCP_STEP_APPROVAL_EXPIRED"),
    ({"decided_at": None}, "MCP_STEP_APPROVAL_EXPIRED"),
], ids=range(4))
def test_an_approval_of_something_else_or_an_old_one(desk: Desk, change: dict[str, Any], code: str) -> None:
    step = desk.propose()
    desk.approve()
    desk.approval.update(change)
    assert refused(desk.gateway.run, step) == code and desk.calls == []


def test_changes_after_the_approval_stop_the_step(desk: Desk) -> None:
    step = desk.propose()
    desk.approve()
    desk.gateway.servers.withdraw_tool("fake", "add")
    assert refused(desk.gateway.run, step) == "MCP_TOOL_NOT_APPROVED"
    tool = desk.gateway.servers.get("fake").tool("add")
    assert tool is not None
    desk.gateway.servers.approve_tool("fake", "add", tool.digest)
    desk.gateway.servers.remove("fake")
    register(desk.gateway.servers, "changed")
    assert refused(desk.gateway.run, step) == "MCP_SERVER_CHANGED_SINCE_APPROVAL"
    desk.gateway.cancel(step)
    assert refused(desk.gateway.run, step) == "MCP_STEP_CANCELLED" and desk.calls == []


def test_an_inactive_project_and_a_missing_audit_stop_the_step(desk: Desk) -> None:
    step = desk.propose()
    desk.approve()
    desk.fail_events = True
    assert refused(desk.gateway.run, step) == "MCP_AUDIT_UNAVAILABLE" and desk.calls == []
    desk.project = ProjectFacts(PROJECT, "P", "ARCHIVED", DataClassification.INTERNAL)
    assert refused(desk.gateway.run, step) == "MCP_PROJECT_NOT_ACTIVE" and desk.calls == []


@pytest.mark.parametrize(("arguments", "code"), [
    ({"a": 1}, "MCP_ARGUMENTS_INVALID"), ({"a": 1, "b": 2, "c": 3}, "MCP_ARGUMENTS_INVALID"),
    ({"a": "1", "b": 2}, "MCP_ARGUMENTS_INVALID"),
])
def test_arguments_are_checked_before_anybody_is_asked(desk: Desk, arguments: dict[str, Any], code: str) -> None:
    assert refused(desk.propose, **arguments) == code and desk.approval == {}


def test_other_projects_and_higher_levels_are_refused(desk: Desk) -> None:
    desk.project = ProjectFacts(PROJECT, "P", "ACTIVE", DataClassification.CONFIDENTIAL)
    assert refused(desk.propose) == "MCP_DATA_LEVEL_TOO_HIGH_FOR_SERVER"
    other = "22222222-2222-4222-8222-222222222222"
    desk.project = ProjectFacts(other, "P", "ACTIVE", DataClassification.PUBLIC)
    assert refused(desk.gateway.propose, "fake", "add", project_id=other, arguments={"a": 1, "b": 2}
                   ) == "MCP_SERVER_NOT_FOR_THIS_PROJECT"


def test_an_error_of_the_tool_is_a_failed_step(desk: Desk) -> None:
    desk.answer = {**ANSWER, "is_error": True, "content": [{"type": "text", "text": "no such record"}]}
    step = desk.propose()
    desk.approve()
    outcome = desk.gateway.run(step)
    assert (outcome.status, outcome.code, outcome.result) == ("FAILED", "MCP_TOOL_REPORTED_ERROR", None)
    assert outcome.reported == "no such record"
    tool = desk.gateway.servers.get("fake").tool("add")
    assert tool is not None and tool.validated_digest is None


@pytest.mark.parametrize("level", [DataClassification.PUBLIC, DataClassification.CONFIDENTIAL,
                                   DataClassification.RESTRICTED])
def test_a_project_whose_level_changed_after_the_approval_stops_the_step(desk: Desk, level: DataClassification) -> None:
    step = desk.propose()
    desk.approve()
    desk.project = ProjectFacts(PROJECT, "P", "ACTIVE", level)
    assert refused(desk.gateway.run, step) == "MCP_PROJECT_LEVEL_CHANGED" and desk.calls == []


def test_a_level_that_changes_while_the_step_starts_stops_the_call(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    step = desk.propose()
    desk.approve()

    def raised(session: Any, project_id: str, kind: str, payload: dict[str, Any]) -> None:
        desk.project = ProjectFacts(PROJECT, "P", "ACTIVE", DataClassification.RESTRICTED)

    monkeypatch.setattr(run_module, "append_sync_event", raised)
    assert desk.gateway.run(step).status == "FAILED" and desk.calls == []


def test_the_server_that_is_called_is_the_one_that_was_approved(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """The registration is exchanged for the moment in which the step reads it, and is back at the next check."""
    step = desk.propose()
    desk.approve()
    servers, real = desk.gateway.servers, desk.gateway.servers.get
    exchanged = [real("fake").model_copy(update={"command": (PYTHON, "-B", str(SERVER), "other")})]

    def started(session: Any, project_id: str, kind: str, payload: dict[str, Any]) -> None:
        if kind == "MCP_STEP_STARTED":
            monkeypatch.setattr(servers, "get", lambda name: exchanged.pop() if exchanged else real(name))

    monkeypatch.setattr(run_module, "append_sync_event", started)
    outcome = desk.gateway.run(step)
    assert (outcome.status, outcome.code, desk.calls) == ("FAILED", "MCP_SERVER_CHANGED_SINCE_APPROVAL", [])


def test_the_approval_says_when_the_command_is_cut(desk: Desk) -> None:
    desk.propose()
    assert "cut" not in desk.approval["proposal_summary"].lower()
    desk.gateway.servers.remove("fake")
    long = tuple(f"--option-{number}={'x' * 90}" for number in range(12))
    desk.gateway.servers.add("fake", project_ids=(PROJECT,), command=(PYTHON, "-B", str(SERVER), "good", *long),
                             max_classification=DataClassification.INTERNAL)
    tool = discover(desk.gateway.servers, "fake").tool("add")
    assert tool is not None
    desk.gateway.servers.approve_tool("fake", "add", tool.digest)
    desk.propose()
    text = desk.approval["proposal_summary"]
    assert "CUT: only the first 900 of" in text and text.index("CUT") < text.index("--option-0")
