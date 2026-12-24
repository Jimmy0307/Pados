# SPDX-License-Identifier: AGPL-3.0-only
"""The project is read again before anything of it is sent: every task, every round, every retry, every start."""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from factory_support import CHANGES, Agents, NoBoundary, edit, factory, git, make_repository, plan, task

from pados.config import Settings
from pados.dev_factory import project_level
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.project_level import Project
from pados.dev_factory.runner import Factory
from pados.enterprise.classification import DataClassification as Level

READ = project_level.read_projects  # before the fixture of conftest.py replaces it


class Registered:
    """The projects table: a person can change it at any moment, and it can be away."""

    def __init__(self, *projects: Project) -> None:
        self.projects, self.away = projects, False

    def __call__(self, _settings: Settings) -> tuple[Project, ...]:
        if self.away:
            raise FactoryError(project_level.UNREADABLE)
        return self.projects

    def change(self, **change: Any) -> None:
        self.projects = tuple(replace(item, **change) for item in self.projects)


class Meanwhile(Agents):
    """Something happens while the agent of call number ``at`` works."""

    def __init__(self, at: int, happens: Callable[[], object], work: list[Any], reviews: list[Any] | None = None) -> None:
        super().__init__(work, reviews or [])
        self.at, self.happens = at, happens

    def __call__(self, agent: str, prompt: str, *, timeout: int) -> Any:
        done = super().__call__(agent, prompt, timeout=timeout)
        if len(self.calls) == self.at:
            self.happens()
        return done


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return make_repository(tmp_path / "repo")


@pytest.fixture
def known(repository: Path) -> Registered:
    return Registered(Project("p1", str(repository), Level.PUBLIC, False))


def held(made: Factory, code: str) -> None:
    with pytest.raises(FactoryError, match=f"^{code}$"):
        made.advance()


def test_a_level_raised_between_two_tasks_stops_the_run_before_the_second(tmp_path: Path, repository: Path, known: Registered) -> None:
    raised = Meanwhile(2, lambda: known.change(level=Level.CONFIDENTIAL), [edit("a.py", "A = 1\n"), edit("b.py", "B = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py"), task("two", "b.py", depends_on=["one"])), raised, projects=known)
    held(made, "PROJECT_LEVEL_RAISED")
    state = made.journal.state()
    assert len(raised.calls) == state["agent_calls"] == 2
    assert {name: (item["status"], item["attempts"]) for name, item in state["tasks"].items()} == {"one": ("DONE", 1), "two": ("PENDING", 0)}
    assert made.journal.events()[-1]["event"] == "PROJECT_HELD" and made.journal.events()[-1]["detail"] == "PROJECT_LEVEL_RAISED"
    held(made, "PROJECT_LEVEL_RAISED")  # and it stays so until a person changes it
    assert len(raised.calls) == 2 and [item["event"] for item in made.journal.events()].count("PROJECT_HELD") == 1
    known.change(level=Level.PUBLIC)
    assert made.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"


@pytest.mark.parametrize(("at", "work", "reviews"), [
    (1, [{"read": ["a.py"]}], []),  # the worker asked for a file
    (1, [edit("a.py", "A = 1\n")], []),  # before the reviewer
    (2, [edit("a.py", "A = 1\n")], [{"read": ["a.py"]}]),  # the reviewer asked for a file
    (2, [edit("a.py", "A = 1\n")], [CHANGES])])  # before the repair
def test_every_round_and_every_retry_reads_it_again(tmp_path: Path, repository: Path, known: Registered, at: int, work: list[Any],
                                                    reviews: list[Any]) -> None:
    agents = Meanwhile(at, lambda: known.change(level=Level.RESTRICTED), work, reviews)
    made = factory(tmp_path, plan(repository, task("one", "a.py"), max_repairs=2), agents, projects=known)
    held(made, "PROJECT_LEVEL_RAISED")
    assert len(agents.calls) == at and made.journal.state()["tasks"]["one"]["status"] == "PENDING"


def test_a_level_raised_between_the_stop_and_the_continuation(tmp_path: Path, repository: Path, known: Registered) -> None:
    agents = Agents([])
    made = factory(tmp_path, plan(repository, task("one", "a.py")), agents, projects=known)
    made.advance(also=lambda: "SERVER_STOPPING")
    known.change(level=Level.INTERNAL)
    held(Factory(made.journal.directory, made.settings, agent=agents, sandbox=made._sandbox_for, projects=known), "PROJECT_LEVEL_RAISED")
    assert agents.calls == []


@pytest.mark.parametrize(("happens", "code"), [
    (lambda known: known.change(archived=True), "PROJECT_IS_ARCHIVED"),
    (lambda known: setattr(known, "projects", ()), "PROJECT_DELETED"),
    (lambda known: setattr(known, "away", True), "PROJECT_LEVEL_UNREADABLE")])
def test_archived_deleted_or_unreadable_sends_nothing_and_can_go_on_later(tmp_path: Path, repository: Path, known: Registered,
                                                                         happens: Callable[[Registered], None], code: str) -> None:
    before = known.projects
    agents = Meanwhile(1, lambda: happens(known), [edit("a.py", "A = 1\n"), edit("a.py", "A = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py")), agents, projects=known)
    held(made, code)
    assert len(agents.calls) == 1
    known.projects, known.away = before, False
    assert made.advance()["status"] == "FINISHED_FOR_HUMAN_REVIEW"


def test_an_accepted_change_is_not_reviewed_again_for_a_raised_project(tmp_path: Path, repository: Path, known: Registered) -> None:
    agents = Agents([edit("a.py", "A = 1\n"), edit("b.py", "B = 1\n")])
    made = factory(tmp_path, plan(repository, task("risky", "a.py", risk="HIGH"), task("two", "b.py")), agents, projects=known)
    [request] = made.advance()["decisions"]
    known.change(level=Level.CONFIDENTIAL)
    with pytest.raises(FactoryError, match="^PROJECT_LEVEL_RAISED$"):
        made.decide(request["decision_id"], "ACCEPT", decided_by="p", reason="")
    assert len(agents.calls) == 4 and [item["decision_id"] for item in made.summary()["decisions"]] == [request["decision_id"]]
    known.change(level=Level.PUBLIC)
    assert made.decide(request["decision_id"], "ACCEPT", decided_by="p", reason="")["status"] == "FINISHED_FOR_HUMAN_REVIEW"


def test_nothing_is_approved_while_the_level_is_refused_or_unknown(tmp_path: Path, repository: Path, known: Registered) -> None:
    known.away = True
    with pytest.raises(FactoryError, match="^PROJECT_LEVEL_UNREADABLE$"):
        factory(tmp_path, plan(repository, task("one", "a.py")), Agents([]), projects=known)
    assert not (tmp_path / "home" / "factory").exists()


# --- which level counts -----------------------------------------------------------------------------------------------
def test_without_a_project_the_plan_decides_and_a_lower_project_does_not_widen_it(repository: Path) -> None:
    closed = plan(repository, task("one", "a.py"), classification="CONFIDENTIAL")
    assert project_level.current(closed, {}, ()) == (Level.CONFIDENTIAL, {})
    assert project_level.current(closed, {}, (Project("p1", str(repository), Level.PUBLIC, False),)) == (Level.CONFIDENTIAL, {"p1": str(repository)})


def test_an_allowed_raise_goes_on(repository: Path, known: Registered) -> None:
    known.change(level=Level.INTERNAL)
    settings = Settings(_env_file=None, PADOS_PRODUCT_LOOP_CLOUD_MAX_CLASSIFICATION="INTERNAL")
    assert project_level.allowed(plan(repository, task("one", "a.py")), {}, known.projects, settings)[0] == Level.INTERNAL


def test_every_project_around_the_repository_and_inside_it_counts(repository: Path) -> None:
    approved = plan(repository, task("one", "a.py"))
    around = Project("around", str(repository.parent), Level.INTERNAL, False)
    here = Project("here", str(repository), Level.PUBLIC, False)
    inside = Project("inside", str(repository / "part"), Level.CONFIDENTIAL, False)
    beside = Project("beside", str(repository) + "2", Level.RESTRICTED, False)
    for projects, level, own in (((around, beside), Level.INTERNAL, {"around"}), ((around, here), Level.INTERNAL, {"around", "here"}),
                                 ((here, inside), Level.CONFIDENTIAL, {"here", "inside"})):
        found = project_level.current(approved, {}, projects)
        assert (found[0], set(found[1])) == (level, own)


def test_no_other_project_stands_in_for_a_deleted_or_archived_one(repository: Path) -> None:
    approved = plan(repository, task("one", "a.py"))
    around = Project("around", str(repository.parent), Level.PUBLIC, False)
    here = Project("here", str(repository), Level.PUBLIC, False)
    inside = Project("inside", str(repository / "part"), Level.PUBLIC, False)
    known = project_level.current(approved, {}, (here, inside))[1]
    for left in ((around, inside), (here,)):
        with pytest.raises(FactoryError, match="^PROJECT_DELETED$"):
            project_level.current(approved, known, left)
    with pytest.raises(FactoryError, match="^PROJECT_IS_ARCHIVED$"):
        project_level.current(approved, {}, (here, replace(inside, archived=True)))


def test_the_project_of_a_skill_counts_too(repository: Path) -> None:
    other = "22222222-2222-4222-8222-222222222222"
    approved = plan(repository, task("one", "a.py"), skills=[{"name": "small-steps", "sha256": "0" * 64, "project_id": other}])
    owner = Project(other, str(repository.parent / "other"), Level.RESTRICTED, False)
    assert project_level.current(approved, {}, (owner,))[0] == Level.RESTRICTED
    for projects, code in (((), "PROJECT_DELETED"), ((replace(owner, archived=True),), "PROJECT_IS_ARCHIVED")):
        with pytest.raises(FactoryError, match=f"^{code}$"):
            project_level.current(approved, {}, projects)


@pytest.mark.skipif(sys.platform != "win32", reason="other names of a folder on Windows")
def test_another_name_of_the_same_folder_finds_the_project(repository: Path) -> None:
    here = Project("here", str(repository), Level.RESTRICTED, False)
    drive, rest = str(repository)[0], str(repository)[2:]
    names = ["\\\\?\\" + str(repository), str(repository).upper()]
    share = f"\\\\localhost\\{drive}$" + rest
    for name in [*names, *([share] if Path(share).is_dir() else [])]:  # the share needs an administrator's rights
        approved = plan(repository, task("one", "a.py"), repository=name)
        assert project_level.current(approved, {}, (here,))[0] == Level.RESTRICTED, name


def test_a_project_that_was_moved_keeps_its_say_and_one_registered_again_takes_over(repository: Path) -> None:
    approved = plan(repository, task("one", "a.py"))
    moved = Project("p1", str(repository.parent / "elsewhere"), Level.RESTRICTED, False)
    assert project_level.current(approved, {"p1": str(repository)}, (moved,))[0] == Level.RESTRICTED
    again = Project("p2", str(repository), Level.PUBLIC, False)
    assert project_level.current(approved, {"p1": str(repository)}, (again,)) == (Level.PUBLIC, {"p2": str(repository)})
    old = Project("p1", str(repository), Level.INTERNAL, True)
    with pytest.raises(FactoryError, match="^PROJECT_IS_ARCHIVED$"):
        project_level.current(approved, {"p1": str(repository)}, (old, again))


def test_a_database_that_does_not_answer_is_not_an_empty_one() -> None:
    settings = Settings(_env_file=None, PADOS_DB_HOST="127.0.0.1", PADOS_DB_PORT=1)
    with pytest.raises(FactoryError, match="^PROJECT_LEVEL_UNREADABLE$"):
        READ(settings)


def test_the_run_remembers_a_project_that_was_registered_later(tmp_path: Path, repository: Path) -> None:
    known, project = Registered(), Project("p1", str(repository), Level.PUBLIC, False)
    agents = Meanwhile(1, lambda: setattr(known, "projects", (project,)), [edit("a.py", "A = 1\n")])
    made = factory(tmp_path, plan(repository, task("one", "a.py")), agents, projects=known, sandbox=lambda _plan, _work: NoBoundary())
    made.advance()
    assert made.journal.state()["projects"] == {"p1": str(repository)} and git(repository, "show", f"{made.summary()['branch']}:a.py") == "A = 1"


def test_a_folder_inside_that_became_a_link_still_counts(tmp_path: Path, repository: Path) -> None:
    """Its files are still in the commit, so an agent can still ask for them."""
    inside, moved = repository / "client", tmp_path / "moved"
    moved.mkdir()
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(inside), str(moved)], check=True, capture_output=True)
    else:
        inside.symlink_to(moved, target_is_directory=True)
    held = Project("inside", str(inside), Level.RESTRICTED, False)
    assert project_level.current(plan(repository, task("one", "a.py")), {}, (held,))[0] == Level.RESTRICTED


def test_a_repository_reached_through_a_link_belongs_to_both_places(tmp_path: Path, repository: Path) -> None:
    link = tmp_path / "area" / "repo"
    link.parent.mkdir()
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(repository)], check=True, capture_output=True)
    else:
        link.symlink_to(repository, target_is_directory=True)
    area = Project("area", str(link.parent), Level.CONFIDENTIAL, False)
    assert project_level.current(plan(repository, task("one", "a.py"), repository=str(link)), {}, (area,))[0] == Level.CONFIDENTIAL
