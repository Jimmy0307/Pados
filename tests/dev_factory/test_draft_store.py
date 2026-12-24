# SPDX-License-Identifier: AGPL-3.0-only
"""Drafts of the page: what a page can write, and that only a typed confirmation at a terminal makes a run of one."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from factory_support import make_repository, plan, task
from typer.testing import CliRunner

from pados.dev_factory import cli, project_level
from pados.dev_factory.draft_store import ASKED, OPEN, STARTED, Draft, DraftStore, drafts_beside
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.project_level import Project
from pados.enterprise.classification import DataClassification
from pados.identity import person

CLI = CliRunner()


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DraftStore:
    monkeypatch.setattr(cli, "_runs", lambda: tmp_path / "home" / "factory")
    return DraftStore(drafts_beside(tmp_path / "home" / "factory"))


@pytest.fixture
def draft(store: DraftStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Draft:
    project = Project("p1", str(tmp_path / "repo"), DataClassification.PUBLIC, False)
    monkeypatch.setattr(project_level, "read_projects", lambda _settings: (project,))
    made = plan(make_repository(tmp_path / "repo"), task("one", "a.py"))
    return store.create("p1", made.model_dump(mode="json", by_alias=True), written_by="PERSON")


def _typing(monkeypatch: pytest.MonkeyPatch, before: Any = None) -> None:
    def typed(prompt: str) -> str:
        if before:
            before()
        return prompt.removeprefix("Type ").split(" to ")[0]

    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", typed)
    monkeypatch.setattr(person, "_account", lambda: "someone")


def test_a_draft_is_asked_for_and_then_approved_at_a_terminal(store: DraftStore, draft: Draft, monkeypatch: pytest.MonkeyPatch) -> None:
    early = CLI.invoke(cli.factory_app, ["approve", draft.draft_id])
    assert early.exit_code == 1 and "DRAFT_NOT_SUBMITTED" in early.output
    asked = store.change(draft.draft_id, 1, status=ASKED)
    piped = CLI.invoke(cli.factory_app, ["approve", draft.draft_id], input=f"{asked.parsed().digest[:8]}\n")
    assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in piped.output and store.read(draft.draft_id) == asked
    _typing(monkeypatch)
    assert CLI.invoke(cli.factory_app, ["approve", draft.draft_id]).exit_code == 0
    done = store.read(draft.draft_id)
    assert done.status == STARTED and (cli._runs() / str(done.run_id) / "plan.json").is_file()
    assert "DRAFT_ALREADY_STARTED" in CLI.invoke(cli.factory_app, ["approve", draft.draft_id]).output
    with pytest.raises(FactoryError, match="^DRAFT_ALREADY_STARTED$"):
        store.delete(draft.draft_id, done.revision)


def test_a_draft_whose_project_was_deleted_becomes_no_run(store: DraftStore, draft: Draft, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = store.change(draft.draft_id, 1, status=ASKED)
    monkeypatch.setattr(project_level, "read_projects", lambda _settings: ())
    _typing(monkeypatch)
    refused = CLI.invoke(cli.factory_app, ["approve", draft.draft_id])
    assert refused.exit_code == 1 and "PROJECT_DELETED" in refused.output
    assert not cli._runs().exists() and store.read(draft.draft_id) == asked


def test_a_draft_that_changes_while_it_is_read_is_not_started(store: DraftStore, draft: Draft, monkeypatch: pytest.MonkeyPatch) -> None:
    store.change(draft.draft_id, 1, status=ASKED)
    _typing(monkeypatch, before=lambda: store.change(draft.draft_id, 2, plan={"goal": "something else"}))
    refused = CLI.invoke(cli.factory_app, ["approve", draft.draft_id])
    assert refused.exit_code == 1 and "DRAFT_CHANGED_SINCE_READ" in refused.output
    assert not cli._runs().exists() and store.read(draft.draft_id).status == OPEN  # an edit takes the request back


@pytest.mark.parametrize("field", ["repository", "python", "base", "classification", "schema"])
def test_a_page_cannot_change_what_the_server_chose(store: DraftStore, draft: Draft, field: str) -> None:
    with pytest.raises(FactoryError, match="^PLAN_FIELD_NOT_EDITABLE$"):
        store.change(draft.draft_id, 1, plan={field: "x"})


def test_changes_are_checked_and_need_the_newest_revision(store: DraftStore, draft: Draft) -> None:
    with pytest.raises(FactoryError, match="^TASK_PATH_INVALID$"):
        store.change(draft.draft_id, 1, plan={"tasks": [task("one", "../outside")]})
    with pytest.raises(FactoryError, match="^PLAN_TEXT_NOT_VISIBLE$"):
        store.change(draft.draft_id, 1, plan={"goal": "tidy \u202eup"})
    assert store.change(draft.draft_id, 1, plan={"goal": "整理"}).revision == 2
    with pytest.raises(FactoryError, match="^DRAFT_CHANGED_SINCE_READ$"):
        store.change(draft.draft_id, 1, plan={"goal": "later"})


@pytest.mark.parametrize("name", ["../plan", "", "x" * 12, "0123456789AB"])
def test_a_crafted_id_is_not_found(store: DraftStore, name: str) -> None:
    with pytest.raises(FactoryError, match="^DRAFT_NOT_FOUND$"):
        store.read(name)


def test_a_damaged_draft_is_listed_and_not_hidden(store: DraftStore, draft: Draft, monkeypatch: pytest.MonkeyPatch) -> None:
    (store.folder / "0123456789ab.json").write_text(json.dumps({"schema": "x"}), encoding="utf-8")
    assert "0123456789ab" in store.all() and draft in store.all()
    monkeypatch.setattr("pados.dev_factory.draft_store.DRAFTS_MAX", 2)
    with pytest.raises(FactoryError, match="^DRAFT_LIMIT_REACHED$"):
        store.create("p1", draft.plan, written_by="PERSON")
    store.delete(draft.draft_id, 1)
    assert store.all() == ["0123456789ab"]


def _written_by(store: DraftStore, draft: Draft, **change: Any) -> None:
    path = store.folder / f"{draft.draft_id}.json"
    document = {**json.loads(path.read_text(encoding="utf-8")), **change}
    path.write_text(json.dumps({key: value for key, value in document.items() if value != "GONE"}), encoding="utf-8")


@pytest.mark.parametrize("value", ["GONE", "", "issue", "SOMEONE", None, 1, ["ISSUE"], {}])
def test_a_draft_without_a_known_origin_is_unreadable(store: DraftStore, draft: Draft, value: Any) -> None:
    _written_by(store, draft, written_by=value)
    with pytest.raises(FactoryError, match="^DRAFT_UNREADABLE$"):
        store.read(draft.draft_id)
    assert store.all() == [draft.draft_id]


def test_a_draft_of_the_first_version_still_loads(store: DraftStore, draft: Draft) -> None:
    """The first version wrote exactly these fields, the origin among them; it knew PERSON and MODEL."""
    first = {"schema": "pados.dev-factory.draft.v1", "draft_id": draft.draft_id, "project_id": "p1", "plan": draft.plan, "status": "DRAFT",
             "revision": 1, "written_by": "MODEL", "model": "small-model", "created_at": draft.created_at, "changed_at": draft.changed_at,
             "run_id": None}
    (store.folder / f"{draft.draft_id}.json").write_text(json.dumps(first), encoding="utf-8")
    assert store.read(draft.draft_id).written_by == "MODEL"


def test_a_draft_can_not_be_made_with_an_unknown_origin(store: DraftStore, draft: Draft) -> None:
    with pytest.raises(FactoryError, match="^DRAFT_UNREADABLE$"):
        store.create("p1", draft.plan, written_by="SOMEONE")
    assert store.all() == [draft]
