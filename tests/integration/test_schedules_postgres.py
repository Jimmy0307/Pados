# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name and requested as a test parameter
"""Schedules on PostgreSQL: asking when due, one open request, answers, sleep, new document versions, two servers.

Needs PADOS_RC2_D4_TEST_DATABASE_URL (a loopback ``pados_rc2_d4_*`` database at the operational head). The tests commit,
because the servers work in transactions of their own; every test has its own project.
"""
from __future__ import annotations

import multiprocessing
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text

from pados.config import get_settings
from pados.control import service as control_service
from pados.loop import scope_authority
from pados.loop import service as loop_service
from pados.project_knowledge.errors import KnowledgeError
from pados.schedules import store
from pados.schedules.firing import Firing, TryLater
from pados.schedules.runner import ScheduleRunner
from pados.schedules.store import ScheduleCreate
from pados.work_management import decisions, http, recovery, request_runs, run_close
from pados.work_management.common import ARCHIVED_PROJECT, WorkRefused
from pados.work_management.request_routes import input_binder
from tests.integration.test_rc2_approval_binding_postgres import _project
from tests.integration.test_sec9_model_call_outside_transaction_postgres import _scope, engine  # noqa: F401

SETTINGS = SimpleNamespace(schedules_enabled=True, project_checks_path="project-checks.json", language_servers_path="language-servers.json")
NOW = datetime(2027, 1, 4, 0, 30, tzinfo=UTC)  # Monday 08:30 in Taipei
FIRST = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)


class Knowledge:
    """One document whose versions a test imports."""

    def __init__(self) -> None:
        self.id, self.latest, self.gone, self.changed = str(uuid4()), 1, False, False

    def document(self, project_id: str, document_id: str) -> dict[str, Any]:
        if self.gone or document_id != self.id:
            raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
        return {"id": self.id, "title": "Plan", "latest_version": {"ordinal": self.latest}}

    def exact_version(self, project_id: str, document_id: str, version: int) -> dict[str, Any]:
        if self.gone or not 1 <= version <= self.latest:
            raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
        digest = ("f" if self.changed else str(version)) * 64
        return {"document_id": document_id, "version": version, "title": "Plan", "file_name": "plan.md",
                "format": "Markdown", "sha256": digest, "text_sha256": digest, "source_sha256": digest,
                "characters": 10, "classification": "INTERNAL", "warnings": [], "units": []}


class Desk:
    def __init__(self, engine: Engine, root: Path) -> None:
        self.scope, self.knowledge = _scope(engine), Knowledge()
        with self.scope() as session:
            self.project = _project(session, root)
        self.firing = Firing(SETTINGS, self.scope, self.knowledge)

    def make(self, *, now: datetime = NOW, **change: Any) -> dict[str, Any]:
        payload = {"title": "Check the guide", "work_kind": "CHECK_LINKS", "trigger": "TIME", "repeat": "DAILY",
                   "at": "08:00", "time_zone": "Asia/Taipei", "idempotency_key": str(uuid4()), **change}
        with self.scope() as session:
            return store.create(session, self.project, ScheduleCreate(**payload), now=now, model_ready=False,
                                bind=input_binder(self.project, self.scope, SETTINGS, self.knowledge),  # type: ignore[arg-type]
                                lookup=lambda document: self.knowledge.document(self.project, document))

    def on_document(self, **change: Any) -> dict[str, Any]:
        return self.make(work_kind="DOCUMENT_TO_MARKDOWN", trigger="DOCUMENT", repeat="", at="", time_zone="",
                         document_id=self.knowledge.id,
                         inputs={"documents": [{"document_id": self.knowledge.id, "version": 1}]}, **change)

    def view(self, schedule: dict[str, Any]) -> dict[str, Any]:
        with self.scope() as session:
            return store.view(session, schedule["id"])

    def states(self, schedule: dict[str, Any]) -> list[str]:
        return [run["state"] for run in self.view(schedule)["history"]]

    def look(self, now: datetime) -> list[str | None]:
        """What the server does in one look, for this project only."""
        done: list[str | None] = []
        with self.scope() as session:
            mine = set(session.execute(text("SELECT r.id::text FROM work_schedule_runs r JOIN work_schedules s ON "
                                            "s.id = r.schedule_id WHERE s.project_id = CAST(:p AS uuid)"),
                                       {"p": self.project}).scalars())
        done += [self.firing.settle(run, now) for run in self.firing.asked() if run in mine]
        done += [self.firing.fire_time(row, now) for row in self.firing.due(now) if row["project_id"] == self.project]
        return done + [self.firing.fire_document(row, now) for row in self.firing.watched()
                       if row["project_id"] == self.project]

    def answer(self, schedule: dict[str, Any], status: str = "APPROVED") -> str:
        run = self.view(schedule)["history"][0]
        with self.scope() as session:
            approval = request_runs.view(session, run["request_id"])["approval"]
            control_service.decide_approval(session, approval["id"], version=approval["version"], status=status, reason="",
                                            idempotency_key=str(uuid4()))
        return str(run["request_id"])

    def request(self, request_id: str) -> dict[str, Any]:
        with self.scope() as session:
            return request_runs.view(session, request_id)

    def change(self, act: Any, schedule: dict[str, Any], **more: Any) -> dict[str, Any]:
        with self.scope() as session:
            return act(session, schedule["id"], self.view(schedule)["revision"], **more)


@pytest.fixture
def desk(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: 0)
    made = Desk(engine, tmp_path / "ws")
    yield made
    with made.scope() as session:
        session.execute(text("DELETE FROM work_schedules WHERE project_id = CAST(:p AS uuid)"), {"p": made.project})


def refused(code: str, act: Any) -> None:
    with pytest.raises(WorkRefused) as raised:
        act()
    assert raised.value.code == code


# --- a time -----------------------------------------------------------------------------------------------------------
def test_a_due_time_asks_and_runs_only_after_the_person_approved(desk: Desk) -> None:
    schedule = desk.make()
    assert schedule["next_run_at"] == FIRST and schedule["upcoming"] == [FIRST, FIRST + DAY, FIRST + 2 * DAY]
    assert desk.look(FIRST - timedelta(seconds=1)) == []
    assert desk.look(FIRST + timedelta(seconds=2)) == ["ASKED"]
    now = desk.view(schedule)
    run = now["history"][0]
    assert (now["asked"], now["next_run_at"], run["due_at"]) == (1, FIRST + DAY, FIRST)
    request = desk.request(run["request_id"])
    assert request["state"] == "WAITING_APPROVAL" and request["loop_id"] is None
    assert request["approval"]["proposal_summary"].startswith("Asked by a schedule (Check the guide).")
    with desk.scope() as session:
        items = decisions.decision_queue(session, None, desk.project)["items"]
    assert [(item["kind"], item["evidence"]["schedule"]["title"]) for item in items] == [("APPROVAL", "Check the guide")]
    closes = datetime.fromisoformat(items[0]["evidence"]["schedule"]["closes_at"])
    assert closes == FIRST + timedelta(hours=24, seconds=2) == run["expires_at"]
    assert desk.look(FIRST + timedelta(minutes=1)) == [None]  # it waits, and nothing starts
    desk.answer(schedule)
    assert desk.look(FIRST + timedelta(minutes=2)) == ["STARTED"]
    assert desk.view(schedule)["history"][0]["loop_status"] == "RUNNING"
    assert desk.look(FIRST + timedelta(minutes=3)) == []


def test_an_open_request_is_never_joined_by_a_second_one_and_expires(desk: Desk) -> None:
    schedule = desk.make(wait_hours=30)
    desk.look(FIRST)
    assert desk.look(FIRST + DAY) == [None, "SKIPPED_WAITING"]
    request = desk.view(schedule)["history"][1]["request_id"]
    late = FIRST + timedelta(hours=31)
    assert desk.look(late) == ["EXPIRED"]
    assert desk.request(request)["state"] == "REFUSED"  # withdrawn: it can not be approved any more
    assert desk.look(FIRST + 2 * DAY) == ["ASKED"]
    assert desk.states(schedule) == ["ASKED", "SKIPPED_WAITING", "EXPIRED"]


def test_a_refusal_is_noted_and_the_next_time_asks_again(desk: Desk) -> None:
    schedule = desk.make()
    desk.look(FIRST)
    desk.answer(schedule, "REJECTED")
    assert desk.look(FIRST + timedelta(minutes=1)) == ["REFUSED"]
    assert desk.look(FIRST + DAY) == ["ASKED"]


@pytest.mark.parametrize(("late", "state", "missed"), [("RUN_ONCE", "ASKED", 3), ("SKIP", "MISSED", 4)])
def test_after_a_sleep_it_asks_once_or_not_at_all(desk: Desk, late: str, state: str, missed: int) -> None:
    schedule = desk.make(late=late)
    awake = FIRST + 3 * DAY + timedelta(hours=5)
    assert desk.look(awake) == [state]
    now = desk.view(schedule)
    assert [(run["state"], run["missed"], run["due_at"]) for run in now["history"]] == [(state, missed, FIRST + 3 * DAY)]
    assert now["next_run_at"] == FIRST + 4 * DAY and desk.look(awake + timedelta(seconds=5)) == (
        [None] if state == "ASKED" else [])


def test_an_approved_request_waits_for_the_other_run_of_the_project(desk: Desk) -> None:
    first, second = desk.make(), desk.make()
    desk.look(FIRST)
    desk.answer(first)
    desk.answer(second)
    assert sorted(desk.look(FIRST + timedelta(minutes=1)), key=str) == [None, "STARTED"]
    runs = [desk.view(item)["history"][0] for item in (first, second)]
    waiting, running = sorted(runs, key=lambda run: run["state"])
    assert (waiting["state"], waiting["approved"], running["approved"]) == ("ASKED", True, False)
    with desk.scope() as session:
        loop_service.cancel_loop(session, running["loop_id"])
    assert desk.look(FIRST + timedelta(minutes=2)) == ["STARTED"]


def test_a_run_with_a_remark_that_is_closed_as_seen_lets_the_scheduled_one_start(desk: Desk, tmp_path: Path) -> None:
    facts = [{"section": "D2", "fact": "Scratches", "kind": "OBSERVATION"}]  # the other sections are missing: a remark
    first = desk.make(work_kind="EIGHT_D_REPORT", inputs={"facts": facts, "language": "en"})
    second = desk.make(at="08:01")
    (tmp_path / "root").mkdir()
    with desk.scope() as session:
        session.execute(text("UPDATE projects SET root_path = :r WHERE id = CAST(:p AS uuid)"),
                        {"r": str(tmp_path / "root"), "p": desk.project})
    later = FIRST + timedelta(minutes=2)
    desk.look(later)
    loop = None
    for schedule in (first, second):
        request = desk.answer(schedule)
        desk.look(later)
        loop = loop or str(desk.request(request)["loop_id"])
    for number in range(1, 9):
        with desk.scope() as session:
            status = loop_service.get_loop(session, loop)["status"]
        if status == "RUNNING":
            loop_service.run_step(get_settings(), loop_id=loop, artifact_root=tmp_path / "artifacts",
                                  idempotency_key=f"step-{number}", session_factory=desk.scope)
    desk.look(later)
    assert (status, desk.states(second)) == ("WAITING_HUMAN", ["ASKED"])
    with desk.scope() as session, pytest.raises(WorkRefused) as raised:
        request_runs.start(session, request, settings=SETTINGS)
    assert (raised.value.code, raised.value.detail) == ("PROJECT_HAS_ACTIVE_RUN", loop)
    with desk.scope() as session:
        assert run_close.close_seen(session, loop)["status"] == "CANCELLED"
    desk.look(later)
    assert (desk.states(first), desk.states(second)) == (["STARTED"], ["STARTED"])
    assert desk.request(request)["loop_status"] == "RUNNING"


def test_the_end_by_count_and_by_date(desk: Desk) -> None:
    counted = desk.make(max_requests=1)
    assert counted["upcoming"] == [FIRST]
    dated = desk.make(ends_on=date(2027, 1, 5))
    once = desk.make(repeat="ONCE", on=date(2027, 1, 5))
    assert desk.look(FIRST) == ["ASKED"] * 3
    ended = [desk.view(item) for item in (counted, dated, once)]
    assert [(item["status"], item["status_code"], item["next_run_at"]) for item in ended] == [
        ("ENDED", "SCHEDULE_COUNT_REACHED", None), ("ENDED", "SCHEDULE_LAST_TIME_PASSED", None),
        ("ENDED", "SCHEDULE_LAST_TIME_PASSED", None)]
    desk.answer(counted)
    assert "STARTED" in desk.look(FIRST + timedelta(minutes=1))  # what was asked can still be approved
    refused("SCHEDULE_NEVER_DUE", lambda: desk.make(ends_on=date(2027, 1, 1)))


def test_pause_resume_and_delete(desk: Desk) -> None:
    schedule = desk.make()
    with desk.scope() as session:
        refused("SCHEDULE_CHANGED_SINCE_READ", lambda: store.pause(session, schedule["id"], 9))
    desk.look(FIRST)
    assert desk.change(store.pause, schedule)["status"] == "PAUSED"
    assert desk.look(FIRST + 2 * DAY) == ["EXPIRED"]  # nothing new; the open one still ends
    back = desk.change(store.resume, schedule, now=FIRST + 5 * DAY + timedelta(hours=1), lookup=None)
    assert (back["status"], back["next_run_at"]) == ("ACTIVE", FIRST + 6 * DAY)  # nothing is made up for
    assert desk.look(FIRST + 6 * DAY) == ["ASKED"]
    request = desk.view(schedule)["history"][0]["request_id"]
    desk.change(store.delete, schedule, now=FIRST + 6 * DAY)
    assert desk.request(request)["state"] == "REFUSED"
    with desk.scope() as session:
        assert store.list_schedules(session, desk.project) == []
        refused("SCHEDULE_NOT_FOUND", lambda: store.view(session, schedule["id"]))


def test_an_archived_project_asks_nothing(desk: Desk) -> None:
    desk.make()
    with desk.scope() as session:
        session.execute(text("UPDATE projects SET status = 'archived' WHERE id = CAST(:p AS uuid)"), {"p": desk.project})
    assert desk.look(FIRST) == []


def test_the_same_key_is_the_same_schedule(desk: Desk) -> None:
    first, again = desk.make(idempotency_key="k"), desk.make(idempotency_key="k")
    assert first["id"] == again["id"]
    refused("SCHEDULE_IDEMPOTENCY_CONTENT_CONFLICT", lambda: desk.make(idempotency_key="k", at="09:00"))


# --- what is frozen, and what is in trouble ---------------------------------------------------------------------------
def test_a_document_that_is_not_what_was_chosen_is_not_used(desk: Desk) -> None:
    schedule = desk.make(work_kind="DOCUMENT_TO_MARKDOWN",
                         inputs={"documents": [{"document_id": desk.knowledge.id, "version": 1}]})
    desk.knowledge.latest = 2
    assert desk.look(FIRST) == ["ASKED"]
    run = desk.view(schedule)["history"][0]
    assert desk.request(run["request_id"])["step"]["inputs"]["documents"][0]["version"] == 1  # frozen
    desk.answer(schedule, "REJECTED")
    desk.look(FIRST + timedelta(minutes=1))
    desk.knowledge.changed = True
    assert desk.look(FIRST + DAY) == ["FAILED"]
    now = desk.view(schedule)
    assert now["history"][0]["code"] == "WORK_DOCUMENT_CHANGED" and now["next_run_at"] == FIRST + 2 * DAY


def test_a_short_trouble_keeps_the_time_due(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    schedule = desk.make()
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: None)
    with pytest.raises(TryLater):
        desk.look(FIRST)
    assert desk.states(schedule) == [] and desk.view(schedule)["next_run_at"] == FIRST
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: 0)
    assert desk.look(FIRST + timedelta(minutes=1)) == ["ASKED"]


def test_a_long_trouble_loses_neither_a_time_nor_a_version(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    once = desk.make(repeat="ONCE", on=date(2027, 1, 5))
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: None)
    with pytest.raises(TryLater):
        desk.look(FIRST + timedelta(hours=3))
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: 0)
    watching = desk.on_document()
    desk.knowledge.latest = 2
    assert desk.look(FIRST + timedelta(hours=4)) == ["ASKED", "ASKED"]
    monkeypatch.setattr(scope_authority, "read_current_scope_version", lambda *_: None)
    desk.knowledge.latest = 3
    with pytest.raises(TryLater):
        desk.look(FIRST + timedelta(hours=5))
    assert desk.states(watching) == ["ASKED"] and desk.view(watching)["document_seen"] == 2  # the older one still waits
    assert desk.states(once) == ["ASKED"]


def test_a_model_that_is_not_ready_yet_costs_no_time(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    schedule = desk.make()
    with desk.scope() as session:
        session.execute(text("UPDATE work_schedules SET work_kind = 'SUMMARIZE' WHERE id = CAST(:id AS uuid)"),
                        {"id": schedule["id"]})
    monkeypatch.setattr(http, "model_ready", lambda *_: False)
    with pytest.raises(TryLater, match="LOCAL_MODEL_NOT_READY"):
        desk.look(FIRST)
    assert desk.states(schedule) == [] and desk.view(schedule)["next_run_at"] == FIRST


def test_a_picture_draft_waits_for_a_model_that_sees(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    schedule = desk.make()
    with desk.scope() as session:
        session.execute(text("UPDATE work_schedules SET work_kind = 'DESCRIBE_PICTURE' WHERE id = CAST(:id AS uuid)"),
                        {"id": schedule["id"]})
        with pytest.raises(WorkRefused, match="NO_LOCAL_MODEL_SEES_PICTURES"):  # a model that only reads text is ready
            store.create(session, desk.project, ScheduleCreate(
                title="Read the sign", work_kind="DESCRIBE_PICTURE", trigger="TIME", repeat="DAILY", at="08:00",
                time_zone="Asia/Taipei", idempotency_key="sees-1"), now=NOW, model_ready=frozenset(), bind=None, lookup=None)
    monkeypatch.setattr(http, "model_ready", lambda *_: True)
    monkeypatch.setattr(http.governed, "model_that_sees", lambda *_: None)
    with pytest.raises(TryLater, match="NO_LOCAL_MODEL_SEES_PICTURES"):
        desk.look(FIRST)
    assert desk.states(schedule) == [] and desk.view(schedule)["next_run_at"] == FIRST


def test_a_closed_request_of_a_schedule_can_not_be_opened_again(desk: Desk) -> None:
    schedule = desk.make()
    desk.look(FIRST)
    request = desk.answer(schedule, "REJECTED")

    def again() -> None:
        with desk.scope() as session:
            request_runs.propose(session, request)

    refused("REQUEST_BELONGS_TO_A_SCHEDULE", again)


def test_nothing_starts_in_an_archived_project(desk: Desk) -> None:
    schedule = desk.make()
    desk.look(FIRST)
    request = desk.answer(schedule)

    def mark(status: str) -> None:
        with desk.scope() as session:
            session.execute(text("UPDATE projects SET status = :s WHERE id = CAST(:p AS uuid)"), {"s": status, "p": desk.project})

    with desk.scope() as session:
        before = str(session.execute(text("SELECT status FROM projects WHERE id = CAST(:p AS uuid)"), {"p": desk.project}).scalar_one())
    mark(ARCHIVED_PROJECT)
    assert desk.look(FIRST + timedelta(minutes=1)) == [None] and desk.request(request)["state"] == "APPROVED"
    mark(before)
    assert desk.look(FIRST + timedelta(minutes=2)) == ["STARTED"]


def test_a_start_that_is_refused_is_shown_and_stays_in_recovery(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    schedule = desk.make()
    desk.look(FIRST)
    desk.answer(schedule)

    def _refuse(*_a: object, **_k: object) -> None:
        raise WorkRefused("TASK_ENVELOPE_SCOPE_STALE")

    monkeypatch.setattr(request_runs, "start", _refuse)
    assert desk.look(FIRST + timedelta(minutes=1)) == ["FAILED"]
    assert desk.view(schedule)["history"][0]["code"] == "TASK_ENVELOPE_SCOPE_STALE"
    with desk.scope() as session:
        assert [item["code"] for item in recovery.recovery_items(session, None, desk.project)["items"]] == [
            "APPROVED_NOT_STARTED"]


# --- a new version of a document --------------------------------------------------------------------------------------
def test_a_new_version_asks_for_that_version_and_replaces_an_unanswered_one(desk: Desk) -> None:
    schedule = desk.on_document()
    assert desk.look(NOW) == [None]
    desk.knowledge.latest = 2
    assert desk.look(NOW) == ["ASKED"]
    first = desk.view(schedule)["history"][0]
    assert desk.request(first["request_id"])["step"]["inputs"]["documents"][0]["version"] == 2
    desk.knowledge.latest = 4  # two more, faster than anyone looked
    assert "ASKED" in desk.look(NOW + timedelta(minutes=1))
    history = desk.view(schedule)["history"]
    assert [(run["state"], run["document_version"], run["missed"]) for run in history] == [
        ("ASKED", 4, 1), ("REPLACED", 2, 0)]
    assert desk.request(first["request_id"])["state"] == "REFUSED"
    desk.answer(schedule)
    assert "STARTED" in desk.look(NOW + timedelta(minutes=2))


def test_versions_imported_during_a_pause_do_not_ask(desk: Desk) -> None:
    schedule = desk.on_document()
    desk.change(store.pause, schedule)
    desk.knowledge.latest = 3
    assert desk.look(NOW) == []
    desk.change(store.resume, schedule, now=NOW, lookup=lambda found: desk.knowledge.document(desk.project, found))
    assert desk.look(NOW) == [None]
    desk.knowledge.latest = 4
    assert desk.look(NOW) == ["ASKED"]


def test_a_removed_document_pauses_the_schedule(desk: Desk) -> None:
    schedule = desk.on_document()
    desk.knowledge.gone = True
    desk.look(NOW)
    now = desk.view(schedule)
    assert (now["status"], now["status_code"]) == ("PAUSED", "SCHEDULE_DOCUMENT_GONE")


def test_the_watched_document_must_be_part_of_the_request(desk: Desk) -> None:
    other = str(uuid4())
    refused("SCHEDULE_DOCUMENT_NOT_IN_REQUEST", lambda: desk.make(
        work_kind="DOCUMENT_TO_MARKDOWN", trigger="DOCUMENT", repeat="", at="", time_zone="", document_id=other,
        inputs={"documents": [{"document_id": desk.knowledge.id, "version": 1}]}))


# --- more than one server, and a restart ------------------------------------------------------------------------------
def _fire(url: str, row: dict[str, Any]) -> str | None:
    """In a process of its own, as a second server would."""
    scope_authority.read_current_scope_version = lambda *_: 0  # type: ignore[assignment]
    return Firing(SETTINGS, _scope(create_engine(url))).fire_time(row, FIRST)


def test_four_server_processes_ask_once(desk: Desk, engine: Engine) -> None:
    schedule = desk.make()
    row = next(item for item in desk.firing.due(FIRST) if item["project_id"] == desk.project)
    url = engine.url.render_as_string(hide_password=False)
    with multiprocessing.get_context("spawn").Pool(4) as pool:
        states = pool.starmap(_fire, [(url, row)] * 8)
    assert sorted(states, key=str) == [*["ASKED"], *[None] * 7]
    assert desk.states(schedule) == ["ASKED"] and desk.view(schedule)["asked"] == 1


def test_a_new_runner_goes_on_where_the_old_one_stopped(desk: Desk) -> None:
    schedule = desk.make()

    def server(now: datetime) -> ScheduleRunner:
        return ScheduleRunner(SETTINGS, desk.scope, knowledge=desk.knowledge, now=lambda: now)

    server(FIRST).look_once()
    desk.answer(schedule)
    server(FIRST + timedelta(minutes=1)).look_once()  # another process: nothing is kept in memory
    assert desk.states(schedule) == ["STARTED"]


def test_the_runner_thread_says_how_it_is(desk: Desk) -> None:
    def _away(_settings: object) -> Any:
        raise RuntimeError("DATABASE_AWAY: no detail")

    runner = ScheduleRunner(SETTINGS, _away, look_seconds=0.01)
    assert runner.state() == "NOT_STARTED"
    runner.look_once()
    runner.start()
    assert runner.view() == {"state": "TROUBLE", "error": "DATABASE_AWAY"}
    runner.stop()
    assert runner.state() == "STOPPED"
    assert ScheduleRunner(SimpleNamespace(schedules_enabled=False), desk.scope).state() == "OFF"
