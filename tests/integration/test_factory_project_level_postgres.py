# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixture is imported by name and requested as a test parameter
"""The factory reads the project's level from PostgreSQL, in this process and in the one that the server starts."""
from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from pados.config import Settings
from pados.control.product_projects import ProjectCreate, create_project
from pados.dev_factory import project_level
from pados.dev_factory.plan import PLAN_SCHEMA, FactoryError, Plan, parse_plan
from pados.dev_factory.runner import Factory
from pados.enterprise.classification import DataClassification as Level
from pados.factory_desk import supervisor
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401

RUN = "20261224-0a1b2c3d"


@pytest.fixture
def settings(session: Session) -> Settings:
    url = make_url(session.get_bind().engine.url)  # type: ignore[union-attr]
    return Settings(_env_file=None, PADOS_DB_HOST=url.host, PADOS_DB_PORT=url.port, PADOS_DB_NAME=url.database,
                    PADOS_DB_USER=url.username, PADOS_DB_PASSWORD=url.password)


@pytest.fixture
def project(session: Session, tmp_path: Path) -> Iterator[str]:
    """Committed, because another connection reads it; taken away again."""
    made = _project(session, tmp_path / "repo")
    set_to(session, made, classification="public")
    yield made
    session.rollback()
    session.execute(text("DELETE FROM projects WHERE id = CAST(:id AS uuid)"), {"id": made})
    session.commit()


def set_to(session: Session, project: str, *, classification: str = "public", status: str = "active") -> None:
    session.execute(text("UPDATE projects SET classification = :level, status = :status WHERE id = CAST(:id AS uuid)"),
                    {"id": project, "level": classification, "status": status})
    session.commit()


@pytest.fixture
def approved(tmp_path: Path, project: str) -> Plan:
    root = tmp_path / "repo"
    (root / "a.py").write_text("A = 0\n", encoding="utf-8")
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@example.com")
    for argv in (("init", "--quiet"), ("add", "--all"), ("commit", "--quiet", "-m", "base")):
        subprocess.run([*git, *argv], cwd=root, check=True, capture_output=True)
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()
    return parse_plan({"schema": PLAN_SCHEMA, "goal": "g", "repository": str(root), "base": base, "classification": "PUBLIC",
                       "python": sys.executable, "checks": [{"name": "compiles", "argv": ["{python}", "-m", "compileall", "-q", "."]}],
                       "tasks": [{"task_id": "one", "objective": "x", "paths": ["a.py"], "checks": ["compiles"]}]})


def test_a_change_is_seen_at_the_next_look(session: Session, settings: Settings, project: str, approved: Plan) -> None:
    def look() -> Level:
        return project_level.allowed(approved, {project: approved.repository}, project_level.read_projects(settings), settings)[0]

    assert look() == Level.PUBLIC
    for change, code in (({"classification": "internal"}, "PROJECT_LEVEL_RAISED"), ({"classification": "no such level"}, "PROJECT_LEVEL_RAISED"),
                         ({"status": "archived"}, "PROJECT_IS_ARCHIVED")):
        set_to(session, project, **change)
        with pytest.raises(FactoryError, match=f"^{code}$"):
            look()
    set_to(session, project)
    assert look() == Level.PUBLIC
    with pytest.raises(FactoryError, match="^PROJECT_DELETED$"):
        project_level.allowed(approved, {str(uuid4()): approved.repository}, (), settings)


def test_a_table_that_is_locked_or_a_wrong_password_is_no_answer(session: Session, settings: Settings, project: str,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_level, "_ANSWER_MILLISECONDS", "200")
    session.execute(text("LOCK TABLE projects IN ACCESS EXCLUSIVE MODE"))
    for asked in (settings, settings.model_copy(update={"db_name": "no_such_database"})):
        with pytest.raises(FactoryError, match="^PROJECT_LEVEL_UNREADABLE$"):
            project_level.read_projects(asked)


@pytest.mark.parametrize(("change", "code"), [({"classification": "confidential"}, "PROJECT_LEVEL_RAISED"),
                                              ({"status": "archived"}, "PROJECT_IS_ARCHIVED")])
def test_the_process_of_the_server_reads_the_servers_database(session: Session, settings: Settings, project: str, approved: Plan,
                                                             tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, str],
                                                             code: str) -> None:
    """The real process: its environment names another database and holds no password, so it must use what it was told."""
    home = tmp_path / "home"
    made = Factory(home / "factory" / RUN, settings)
    made.start(approved, approved_digest=approved.digest, approved_by="test", project_id=project)
    assert made.journal.state()["projects"] == {project: str(tmp_path / "repo")}
    set_to(session, project, **change)
    monkeypatch.setenv("PADOS_HOME", str(home))
    monkeypatch.setenv("PADOS_DB_NAME", "no_such_database")
    process = supervisor.spawn(made.journal.directory, settings)
    process.wait(120)
    assert json.loads(process.communicate()[0]) == {"outcome": "REFUSED", "code": code}
    assert made.journal.state()["agent_calls"] == 0


def test_a_project_made_by_a_browser_session_cannot_lower_the_level(session: Session, settings: Settings, tmp_path: Path) -> None:
    """A session can register a new project inside the workspace of a stricter one. The stricter one still counts."""
    workspace = tmp_path / "workspace"
    outer = _project(session, workspace)
    session.execute(text("UPDATE projects SET classification = 'restricted' WHERE id = CAST(:id AS uuid)"), {"id": outer})
    made = create_project(session, settings.model_copy(update={"product_workspace_root": str(workspace)}),
                          ProjectCreate(name=f"inner-{uuid4()}", classification="PUBLIC", idempotency_key=str(uuid4())))
    projects = project_level.projects_in(session)
    [inner] = [item for item in projects if item.project_id == made["project_id"]]
    root = Path(inner.root)
    plan = parse_plan({"schema": PLAN_SCHEMA, "goal": "g", "repository": str(root), "base": "0" * 40, "classification": "PUBLIC",
                       "python": sys.executable, "checks": [{"name": "c", "argv": ["{python}"]}],
                       "tasks": [{"task_id": "one", "objective": "x", "paths": ["a.py"], "checks": ["c"]}]})
    assert inner.level == Level.PUBLIC
    with pytest.raises(FactoryError, match="^PROJECT_LEVEL_RAISED$"):
        project_level.allowed(plan, {}, projects, settings)
