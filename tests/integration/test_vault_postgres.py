# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""A project as Obsidian notes and the way back as proposals, over HTTP, on PostgreSQL and a real folder."""
from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.memory import service
from pados.memory_desk import changes, reads
from pados.project_knowledge.errors import KnowledgeError
from pados.vault.routes import register_vault_routes
from pados.work_management import goals, tasks
from pados.work_management.goals import GoalCreate
from pados.work_management.tasks import TaskCreate
from tests.integration.test_memory_search_postgres import remember
from tests.integration.test_rc2_approval_binding_postgres import _project, session  # noqa: F401


@dataclass
class Documents:
    """The knowledge service's list, as far as the vault reads it."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    broken: bool = False

    def list_documents(self, _project_id: str, *, archived: bool, limit: int, offset: int) -> dict[str, Any]:
        assert not archived
        if self.broken:
            raise KnowledgeError("KNOWLEDGE_NOT_CONFIGURED")
        return {"documents": self.rows[offset:offset + limit], "total": len(self.rows)}


@dataclass
class World:
    session: Session
    project: str
    vault: Path
    client: TestClient
    documents: Documents
    settings: SimpleNamespace

    @property
    def root(self) -> str:
        return f"/control/projects/{self.project}/vault"

    def export(self) -> dict[str, Any]:
        answer = self.client.post(f"{self.root}/export")
        assert answer.status_code == 200, answer.text
        return dict(answer.json()["export"])

    def preview(self) -> dict[str, dict[str, Any]]:
        answer = self.client.get(f"{self.root}/preview")
        assert answer.status_code == 200, answer.text
        return {item["path"]: item for item in answer.json()["edits"]}

    def bring_in(self, *edits: dict[str, Any]) -> Any:
        return self.client.post(f"{self.root}/import", json={
            "items": [{"path": item["path"], "sha256": item["sha256"]} for item in edits]})

    def note(self, start: str) -> Path:
        found = [path for path in (self.vault / "PADOS").rglob("*.md") if path.name.startswith(start)]
        assert len(found) == 1, [path.name for path in found]
        return found[0]

    def everything(self) -> str:
        return "\n".join(path.read_text(encoding="utf-8") for path in (self.vault / "PADOS").rglob("*.md"))


def edit(path: Path, old: str, new: str) -> None:
    content = path.read_text(encoding="utf-8")
    assert old in content
    path.write_text(content.replace(old, new), encoding="utf-8")


@pytest.fixture
def world(session: Session, tmp_path: Path) -> World:
    vault = tmp_path / "vault"
    vault.mkdir()
    settings = SimpleNamespace(obsidian_vault=str(vault), obsidian_max_classification="INTERNAL")
    app, documents = FastAPI(), Documents()

    @contextmanager
    def shared(_settings: Any) -> Iterator[Session]:
        with session.begin_nested():
            yield session

    register_vault_routes(app, settings, control_auth=Depends(lambda: None), session_scope=shared,
                          knowledge=documents)  # type: ignore[arg-type]
    return World(session, _project(session, tmp_path / "ws"), vault, TestClient(app), documents, settings)


def work(world: World) -> tuple[str, str, str]:
    goal = goals.create_goal(world.session, world.project, GoalCreate(
        objective="整理文件", desired_outcomes=["文件齊全"], success_criteria=["沒有壞連結"], idempotency_key=f"g-{uuid4()}"))
    made = [str(tasks.create_task(world.session, world.project, goal.root_id, TaskCreate(
        title=title, work_kind="CHECK_LINKS", idempotency_key=f"t-{uuid4()}"))["id"]) for title in ("先做", "後做")]
    tasks.add_dependency(world.session, world.project, goal.root_id, made[1], made[0])
    return goal.root_id, made[0], made[1]


def test_a_project_becomes_linked_notes(world: World, tmp_path: Path) -> None:
    goal, first, _second = work(world)
    remember(world.session, world.project, "備份規則", "每天備份。", source_uri=str(tmp_path / "ws" / "guide.md"))
    changes.propose_decision(world.session, world.project, changes.DecisionProposal(question="用哪個？", decision="甲", reason="快"))
    source = tmp_path / "ws" / "report.txt"
    source.write_text("evidence", encoding="utf-8")
    service.register_artifact(world.session, project_id=world.project, path=source, artifact_type="report")
    world.documents.rows = [{"id": "d1", "title": "公開", "classification": "INTERNAL", "version_count": 2},
                            {"id": "d2", "title": "機密內容", "classification": "RESTRICTED", "version_count": 1}]
    report = world.export()
    assert report["skipped"] == [] and report["left_out"]["documents"] == 1
    later = world.note("後做").read_text(encoding="utf-8")
    assert f"/Tasks/先做 {first[:8]}|先做]]" in later and f"/Goals/整理文件 {goal[:8]}|整理文件]]" in later
    everything = world.everything()
    assert "公開, INTERNAL" in everything and "機密內容" not in everything
    assert "report.txt" in world.note("證據清單").read_text(encoding="utf-8")
    assert str(tmp_path) not in everything and tmp_path.as_posix() not in everything and "guide" in everything
    assert "PROPOSED" in world.note("用哪個").read_text(encoding="utf-8")
    again = world.export()
    assert again["written"] == 0 and again["unchanged"] == report["written"]


def test_the_zip_holds_the_same_notes(world: World) -> None:
    remember(world.session, world.project, "規則", "內容")
    world.settings.obsidian_vault = ""
    assert world.client.get(world.root).json()["vault"]["state"] == "VAULT_NOT_CONFIGURED"
    assert world.client.post(f"{world.root}/export").json()["detail"] == "VAULT_NOT_CONFIGURED"
    answer = world.client.get(f"{world.root}/archive")
    assert answer.headers["content-type"] == "application/zip" and "attachment" in answer.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(answer.content)) as made:
        assert any("/Memory/規則 " in name for name in made.namelist())


def test_another_project_never_appears(world: World, tmp_path: Path) -> None:
    other = _project(world.session, tmp_path / "other")
    remember(world.session, other, "別人的祕密計畫", "不該出現")
    remember(world.session, world.project, "自己的", "內容")
    world.export()
    assert "別人的" not in world.everything() and "不該出現" not in world.everything()


def test_a_project_above_the_ceiling_is_refused(world: World) -> None:
    world.session.execute(text("UPDATE projects SET classification = 'restricted' WHERE id = CAST(:p AS uuid)"),
                          {"p": world.project})
    for answer in (world.client.post(f"{world.root}/export"), world.client.get(f"{world.root}/archive")):
        assert answer.status_code == 403 and answer.json()["detail"] == "VAULT_PROJECT_ABOVE_CEILING"
    assert list(world.vault.iterdir()) == []


def test_notes_are_written_without_a_knowledge_database(world: World) -> None:
    world.documents.broken = True
    world.export()
    assert "KNOWLEDGE" in world.note("文件清單").read_text(encoding="utf-8")


def test_an_edited_memory_comes_back_as_a_candidate_that_replaces_it(world: World) -> None:
    old = remember(world.session, world.project, "連接埠", "使用 8088。")
    world.export()
    assert world.preview() == {}
    note = world.note("連接埠")
    edit(note, "使用 8088。", "使用 9000。")
    found, = world.preview().values()
    assert (found["status"], found["target"], found["replaces"]) == ("READY", "MEMORY_CANDIDATE", old)
    assert found["changes"] == [{"name": "text", "before": "使用 8088。", "after": "使用 9000。"}]
    made = world.bring_in(found).json()["proposals"][0]
    detail = reads.memory_detail(world.session, world.project, made["id"])["memory"]
    assert detail["state"] == "CANDIDATE" and detail["text"] == "使用 9000。" and detail["replaces"]["id"] == old
    assert reads.memory_detail(world.session, world.project, old)["memory"]["state"] == "HUMAN_CONFIRMED"
    # The same edit again makes nothing new, and the next export brings the note back to what is in force.
    assert world.preview()[found["path"]]["status"] == "IMPORTED"
    assert world.bring_in(found).json()["proposals"][0]["status"] == "IMPORTED"
    assert world.export()["skipped"] == [] and "使用 8088。" in note.read_text(encoding="utf-8")


def test_an_edit_of_a_record_that_changed_since_is_a_conflict(world: World) -> None:
    memory = remember(world.session, world.project, "規則", "舊內容", confirm=False)
    world.export()
    edit(world.note("規則"), "舊內容", "我的內容")
    changes.confirm(world.session, world.project, memory, changes.ConfirmMemory(version=1), actor="operator:control-token")
    found, = world.preview().values()
    assert (found["status"], found["reason"]) == ("CONFLICT", "CHANGED_IN_PADOS")
    refused = world.bring_in(found)
    assert refused.status_code == 409 and refused.json()["detail"] == "VAULT_EDIT_NOT_READY"


def test_an_edited_task_becomes_a_work_request_and_the_task_stays(world: World) -> None:
    goal, first, _second = work(world)
    world.export()
    edit(world.note("先做"), "```text\n先做\n```", "```text\n先做這個\n```")
    found, = world.preview().values()
    made = world.bring_in(found).json()["proposals"][0]
    row = world.session.execute(text("SELECT title, body, status FROM control_work_requests WHERE id = CAST(:i AS uuid)"),
                                {"i": made["id"]}).mappings().one()
    assert row["title"] == "Obsidian: 先做" and "先做這個" in row["body"] and row["status"] == "PENDING_WORKER_ROUTER"
    lineage = goals.list_goals(world.session, world.project)[0]
    assert lineage.root_id == goal
    assert [item["title"] for item in tasks.load_tasks(world.session, lineage) if item["id"] == first] == ["先做"]


def test_inbox_notes_become_proposals_of_their_type(world: World) -> None:
    world.export()
    inbox = world.vault / world.export()["folder"] / "Inbox"
    (inbox / "想法.md").write_text("---\ntype: note\ntitle: 新想法\n---\n內容在這裡", encoding="utf-8")
    (inbox / "決定.md").write_text('---\ntype: "decision"\nreason: 比較快\n---\n採用甲', encoding="utf-8")
    (inbox / "工作.md").write_text("---\r\ntype: work_request\r\n---\r\n請檢查連結", encoding="utf-8")
    (inbox / "雜記.md").write_text("沒有類型", encoding="utf-8")
    (inbox / "鑰匙.md").write_text("---\ntype: note\n---\npassword=" + "hunter2hunter2", encoding="utf-8")
    found = {Path(path).stem: item for path, item in world.preview().items()}
    assert {name: item["status"] for name, item in found.items()} == {
        "想法": "READY", "決定": "READY", "工作": "READY", "雜記": "INVALID", "鑰匙": "INVALID"}
    ready = [item for item in found.values() if item["status"] == "READY"]
    assert {item["status"] for item in world.bring_in(*ready).json()["proposals"]} == {"PROPOSED"}
    listed = {row["title"]: row for row in reads.list_memories(world.session, world.project, reads.Filter())["memories"]}
    assert {row["state"] for row in listed.values()} == {"CANDIDATE"} and listed["新想法"]["decision"] is None
    assert listed["決定"]["decision"]["open"] is True
    assert sum(item["status"] == "IMPORTED" for item in world.preview().values()) == 3
    assert (inbox / "想法.md").exists()  # the person's own file stays


def test_only_what_was_previewed_is_imported(world: World) -> None:
    remember(world.session, world.project, "規則", "內容")
    world.export()
    edit(world.note("規則"), "內容", "第一次")
    found, = world.preview().values()
    edit(world.note("規則"), "第一次", "第二次")
    refused = world.bring_in(found)
    assert refused.status_code == 409 and refused.json()["detail"] == "VAULT_EDIT_CHANGED"
    outside = world.bring_in({"path": "../../x.md", "sha256": "0" * 64})
    assert outside.json()["detail"] == "VAULT_EDIT_CHANGED"


def test_text_that_looks_like_a_credential_is_withheld(world: World) -> None:
    value = "ghp_" + "a1B2" * 9
    world.session.execute(text(
        "INSERT INTO control_work_requests(project_id, title, body, status, idempotency_key) "
        "VALUES (CAST(:p AS uuid), 't', 'b', 'PENDING_WORKER_ROUTER', 'k')"), {"p": world.project})
    memory = remember(world.session, world.project, "規則", "內容")
    world.session.execute(text("UPDATE memory_records SET content_summary = :v WHERE id = CAST(:m AS uuid)"),
                          {"v": f"token {value}", "m": memory})
    world.export()
    assert value not in world.everything() and "withheld" in world.note("規則").read_text(encoding="utf-8")


def test_status_names_the_vault_but_not_its_place(world: World, tmp_path: Path) -> None:
    world.export()
    found = world.client.get(world.root).json()["vault"]
    assert found["state"] == "READY" and found["vault"] == "vault" and found["exported_at"]
    assert str(tmp_path) not in json.dumps(found)
