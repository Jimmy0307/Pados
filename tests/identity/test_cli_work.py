# SPDX-License-Identifier: AGPL-3.0-only
"""The commands for goals, schedules, research and abilities: which route they ask, and what they print.

The answers are written here by hand; ``tests/integration`` and the real run check the routes themselves."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner, Result

from pados.cli.main import app
from pados.identity import cli as client

PROJECT, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
GOAL = {"id": OTHER, "status": "DRAFT", "version": 1, "objective": "Line \x1b[2J one", "desired_outcomes": ["o"],
        "success_criteria": ["c"], "constraints": []}
SCHEDULE = {"id": OTHER, "status": "ACTIVE", "revision": 7, "next_run_at": "2030-01-01T00:00:00Z", "work_kind": "CHECK_LINKS",
            "title": "Weekly"}
ANSWERS: dict[str, Any] = {
    f"GET /control/projects/{PROJECT}/goals": {"goals": [GOAL]},
    f"POST /control/projects/{PROJECT}/goals": {"goal": GOAL},
    f"GET /control/projects/{PROJECT}/goals/{OTHER}": {"goal": GOAL, "tasks": [{"id": OTHER, "title": "Do"}], "plans": []},
    "GET /control/schedules": {"schedules": [SCHEDULE], "runner": {"state": "RUNNING"}},
    f"GET /control/schedules/{OTHER}": {"schedule": SCHEDULE},
    f"POST /control/schedules/{OTHER}/pause": {"schedule": {**SCHEDULE, "status": "PAUSED", "next_run_at": None}},
    f"GET /control/projects/{PROJECT}/research": {"campaigns": []},
    "GET /control/work-kinds": {"kinds": [{"id": "PROJECT_CHECK", "label": {"en": "Check"}, "refusal": "PROJECT_CHECKS_NONE"}],
                                "problems": []},
    "GET /control/models": {"models": [{"model": "small", "provider_name": "Local", "governance": "NOT_MEASURED"}]},
}


@pytest.fixture
def asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    token = tmp_path / "control.token"
    token.write_text("synthetic", encoding="utf-8")
    monkeypatch.setattr(client, "_token_file", lambda _explicit: token)
    seen: list[tuple[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url.path}"
        seen.append((key, json.loads(request.content) if request.content else None))
        if key not in ANSWERS:
            return httpx.Response(404, json={"error": {"code": "GOAL_NOT_FOUND"}})
        return httpx.Response(200, json=ANSWERS[key])

    monkeypatch.setattr(client, "client_factory", lambda base: httpx.Client(base_url=base, transport=httpx.MockTransport(answer)))
    return seen


def _run(*words: str) -> Result:
    return CliRunner().invoke(app, list(words))


def test_goals_are_listed_shown_and_written_as_a_draft(asked: list[tuple[str, Any]]) -> None:
    listed = _run("goal", "list", "--project", PROJECT)
    assert listed.exit_code == 0 and "DRAFT v1" in listed.output and "\x1b" not in listed.output
    shown = _run("goal", "show", OTHER, "--project", PROJECT).output
    assert "Done when: c" in shown and "No plans." in shown
    added = _run("goal", "add", "--project", PROJECT, "--objective", "x", "--outcome", "o", "--criterion", "c")
    assert "confirm it in the Control Center" in added.output
    body = asked[-1][1]
    assert body["objective"] == "x" and body["constraints"] == [] and body["idempotency_key"].startswith("cli:")
    refused = _run("goal", "show", PROJECT, "--project", PROJECT)
    assert refused.exit_code == 1 and "GOAL_NOT_FOUND" in refused.output


def test_a_schedule_is_changed_only_as_the_person_last_saw_it(asked: list[tuple[str, Any]]) -> None:
    assert "Runner: RUNNING" in _run("schedule", "list").output
    assert "PAUSED next=-" in _run("schedule", "pause", OTHER).output
    assert asked[-1] == (f"POST /control/schedules/{OTHER}/pause", {"expected_revision": 7})
    assert "No research campaigns" in _run("research", "list", "--project", PROJECT).output


@pytest.mark.parametrize("group", ["goal", "schedule", "research"])
def test_no_command_confirms_approves_or_accepts(group: str) -> None:
    text = CliRunner().invoke(app, [group, "--help"]).output
    names = {line.replace("│", " ").split()[0] for line in text.splitlines() if line.replace("│", " ").split()}
    assert not names & {"confirm", "approve", "accept", "achieve", "delete"}


def test_abilities_come_from_the_server_and_say_so_when_it_is_away(asked: list[tuple[str, Any]], tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_EXTENSIONS_DIR", str(tmp_path / "extensions"))
    text = _run("abilities", "--project", PROJECT).output
    assert "not now: PROJECT_CHECKS_NONE" in text and "small at Local: NOT_MEASURED" in text and "Skills: none" in text

    def _away(_base: str) -> httpx.Client:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(client, "client_factory", _away)
    found = json.loads(_run("abilities", "--json").stdout)
    assert found["server"] == "API_UNREACHABLE" and found["models"] is None
    assert {"CHECK_LINKS", "PYTHON_SYMBOLS"} <= {kind["id"] for kind in found["kinds"]}
