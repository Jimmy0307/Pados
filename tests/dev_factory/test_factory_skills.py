"""A skill reaches the worker only through the approved plan, and only while a person allows it."""
from __future__ import annotations

from pathlib import Path

import pytest
from factory_support import Agents, NoBoundary, edit, make_repository, plan, task

from pados.config import get_settings
from pados.dev_factory import cli, project_level
from pados.dev_factory.plan import FactoryError, SkillChoice
from pados.dev_factory.project_level import Project
from pados.dev_factory.runner import Factory
from pados.enterprise.classification import DataClassification
from pados.factory_desk.run_detail import run_detail
from pados.skills.store import SkillStore

PROJECT = "11111111-1111-4111-8111-111111111111"
TEXT = ("---\nname: small-steps\nversion: 1.0.0\npurpose: p\ninputs:\nrequires:\nlicence: MIT\nsource: own\n---\n"
        "Change one thing at a time.\n")


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The project that the skills are enabled for."""
    project = Project(PROJECT, str(tmp_path / "other"), DataClassification.PUBLIC, False)
    monkeypatch.setattr(project_level, "read_projects", lambda _settings: (project,))


def test_a_plan_without_skills_keeps_its_digest(tmp_path: Path) -> None:
    import hashlib
    import json

    made = plan(make_repository(tmp_path / "repo"), task("one", "a.py"))
    before = json.dumps(made.model_dump(mode="json", by_alias=True, exclude={"skills"}), sort_keys=True, ensure_ascii=True)
    assert made.digest == hashlib.sha256(before.encode()).hexdigest()
    chosen = made.model_copy(update={"skills": (SkillChoice(name="small-steps", sha256="0" * 64, project_id=PROJECT),)})
    assert chosen.digest != made.digest


def test_a_chosen_skill_is_in_the_prompt_until_it_is_disabled(tmp_path: Path) -> None:
    settings = get_settings().model_copy(update={"extensions_dir": str(tmp_path / "ext")})
    store = SkillStore(tmp_path / "ext")
    (tmp_path / "s.md").write_text(TEXT, encoding="utf-8")
    entry = store.add(tmp_path / "s.md")
    approved = plan(make_repository(tmp_path / "repo"), task("one", "a.py"),
                    skills=[{"name": "small-steps", "sha256": entry.sha256, "project_id": PROJECT}])
    agents = Agents([edit("a.py", "A = 1\n")])
    factory = Factory(tmp_path / "home" / "factory" / "20260101-00000001", settings, agent=agents,
                      sandbox=lambda plan, work: NoBoundary())
    with pytest.raises(FactoryError, match="SKILL_NOT_ENABLED"):
        factory.start(approved, approved_digest=approved.digest, approved_by="someone")
    store.enable("small-steps", entry.sha256, PROJECT)
    factory.start(approved, approved_digest=approved.digest, approved_by="someone")
    store.disable("small-steps", PROJECT)
    with pytest.raises(FactoryError, match="SKILL_NOT_ENABLED"):
        factory.advance()
    store.enable("small-steps", entry.sha256, PROJECT)
    factory.advance()
    [chosen] = agents.prompts("instructions_chosen_in_the_approved_plan")[0]
    assert chosen == {"name": "small-steps", "text": "Change one thing at a time.\n"}
    assert run_detail(tmp_path / "home" / "factory", "20260101-00000001")["skills"] == [{"name": "small-steps", "sha256": entry.sha256}]


def test_the_text_of_a_skill_is_shown_before_the_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = get_settings().model_copy(update={"extensions_dir": str(tmp_path / "ext")})
    store = SkillStore(tmp_path / "ext")
    (tmp_path / "s.md").write_text(TEXT, encoding="utf-8")
    entry = store.add(tmp_path / "s.md")
    store.enable("small-steps", entry.sha256, PROJECT)
    chosen = plan(make_repository(tmp_path / "repo"), task("one", "a.py"),
                  skills=[{"name": "small-steps", "sha256": entry.sha256, "project_id": PROJECT}])
    seen: list[str] = []

    def person(_prompt: str, _word: str) -> str:
        seen.append(capsys.readouterr().out)
        return "someone"

    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "confirmed", person)
    cli._approved(chosen)  # the one way to an approval, for 'start' and for 'approve'
    assert "Change one thing at a time." in seen[0]
