# SPDX-License-Identifier: AGPL-3.0-only
"""What a project looks like as notes: goals, tasks, decisions, memory, and the lists of evidence and documents.

Every query names the project. A project whose level is above the ceiling the operator set is refused, and documents
above it are only counted. Text that looks like a credential is withheld, and no path of this computer is written.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError, require_uuid
from pados.db.relations import relation_visible
from pados.enterprise.classification import DataClassification, parse_classification
from pados.execution.context import redact
from pados.memory_desk import reads
from pados.vault.notes import NoteField, NoteLink, Record, normalized
from pados.vault.paths import folder_name
from pados.work_management import goals, tasks
from pados.work_management.common import GoalLineage, rows

ROWS_MAX = 2000  # of each kind; what is left out is counted and shown
WITHHELD = "[withheld: this text looks like a credential]"
_IN_NOTES = ("CANDIDATE", "PROMOTED", "HUMAN_CONFIRMED", "CONFLICT_CANDIDATE")


@dataclass(frozen=True)
class DocumentIndex:
    """The project's knowledge documents as the knowledge service lists them, or why there is no list."""

    documents: tuple[dict[str, Any], ...] = ()
    total: int = 0
    unavailable: str | None = None


@dataclass(frozen=True)
class Snapshot:
    project_id: str
    folder: str
    records: tuple[Record, ...]
    left_out: dict[str, int]

    @property
    def titles(self) -> dict[str, str]:
        return {record.key: record.title for record in self.records}


def _field(name: str, heading: str, value: object) -> NoteField:
    text = normalized(str(value or "")).strip()
    shown = redact(text)
    return NoteField(name, heading, text if shown == text else WITHHELD, editable=shown == text)


def _title(value: object) -> str:
    text = str(value or "")
    return text if redact(text) == text else WITHHELD


def _day(value: object) -> str:
    return str(value.isoformat()) if hasattr(value, "isoformat") else str(value or "")


def source_label(uri: str) -> str:
    """Where a memory came from, without the folders of this computer."""
    if redact(uri) != uri:
        return WITHHELD
    scheme = uri.partition(":")[0]
    if uri.lower().startswith("file:") or "\\" in uri or uri.startswith("/") or len(scheme) == 1:
        return f"file: {PurePosixPath(uri.replace(chr(92), '/')).name}"
    return uri


def _goal(goal: GoalLineage, found: Sequence[dict[str, Any]]) -> Record:
    view = goals.goal_view(goal)
    listed = (("desired_outcomes", "期望成果 Desired outcomes"), ("success_criteria", "成功標準 Success criteria"),
              ("constraints", "限制 Constraints"))
    return Record(
        key=f"goal:{view['id']}", kind="goal", folder="Goals", title=_title(view["objective"]), state=str(view["status"]),
        created=_day(view["created_at"]), facts=(("狀態 State", str(view["status"])), ("版本 Version", str(view["version"]))),
        fields=(_field("objective", "目標 Objective", view["objective"]),
                *(_field(name, heading, "\n".join(view[name])) for name, heading in listed)),
        links=tuple(NoteLink("工作 Task", f"task:{row['id']}") for row in found))


def _task(goal: GoalLineage, row: dict[str, Any], needed: Sequence[str]) -> Record:
    state = "DONE_REPORTED" if row["reported_done_at"] else "OPEN"
    criteria = row["acceptance_criteria"]
    links = [NoteLink("目標 Goal", f"goal:{goal.root_id}")]
    if row["parent_id"]:
        links.append(NoteLink("上層工作 Part of", f"task:{row['parent_id']}"))
    return Record(
        key=f"task:{row['id']}", kind="task", folder="Tasks", title=_title(row["title"]), state=state,
        created=_day(row["created_at"]), facts=(("狀態 State", state), ("種類 Kind", str(row["work_kind"]))),
        fields=(_field("title", "標題 Title", row["title"]), _field("description", "說明 Description", row["description"]),
                _field("acceptance_criteria", "驗收條件 Acceptance criteria",
                       "\n".join(criteria) if isinstance(criteria, list) else criteria)),
        links=(*links, *(NoteLink("需要先完成 Depends on", f"task:{item}") for item in needed)))


def _work(session: Session, project_id: str) -> list[Record]:
    made: list[Record] = []
    for goal in goals.list_goals(session, project_id):
        found = tasks.load_tasks(session, goal)
        needs: dict[str, list[str]] = {}
        for task, needed in tasks.load_dependencies(session, goal):
            needs.setdefault(task, []).append(needed)
        made += [_goal(goal, found), *(_task(goal, row, needs.get(str(row["id"]), [])) for row in found)]
    return made


def _decisions(session: Session, project_id: str) -> tuple[list[Record], int]:
    """The decisions that stand: one that a later entry of the ledger answered or replaced is only counted."""
    values = {"p": project_id, "limit": ROWS_MAX}
    where = """FROM memory_decisions d WHERE d.project_id = CAST(:p AS uuid)
               AND NOT EXISTS (SELECT 1 FROM memory_decisions l WHERE l.supersedes_decision_id = d.id)"""
    found = rows(session, "SELECT d.id::text AS id, d.question, d.decision, d.rationale, d.status, d.decided_by, "
                 f"d.created_at {where} ORDER BY d.created_at DESC, d.id LIMIT :limit", values)
    total = int(rows(session, "SELECT count(*) AS n FROM memory_decisions WHERE project_id = CAST(:p AS uuid)",
                     values)[0]["n"])
    return [Record(
        key=f"decision:{row['id']}", kind="decision", folder="Decisions", title=_title(row["question"]),
        state=str(row["status"]), created=_day(row["created_at"]),
        facts=(("狀態 State", str(row["status"])), ("決定者 Decided by", str(row["decided_by"] or "-"))),
        fields=(_field("decision", "決定 Decision", row["decision"]), _field("reason", "理由 Reason", row["rationale"])))
        for row in found], total - len(found)


def _memory(session: Session, project_id: str) -> tuple[list[Record], int]:
    """Memories in force or proposed. A decision's memory is left to the decision note, which says the same."""
    found = [row for row in reads.current_rows(session, project_id, _IN_NOTES, ROWS_MAX + 1)
             if not str(row["source_uri"]).startswith("decision:")]
    made = []
    for row in found[:ROWS_MAX]:
        facts = [("狀態 State", str(row["state"])), ("新鮮度 Freshness", str(row["freshness_status"])),
                 ("來源 Source", source_label(str(row["source_uri"])))]
        facts += [(label, source_label(str(row[name]))) for label, name in (
            ("證據 Evidence", "evidence_ref"), ("結果 Result", "result_ref")) if row[name]]
        links = (NoteLink("取代 Replaces", f"memory:{row['replaces_id']}"),) if row["replaces_id"] else ()
        made.append(Record(
            key=f"memory:{row['id']}", kind="memory", folder="Memory", title=_title(row["title"]), state=str(row["state"]),
            created=_day(row["created_at"]), facts=tuple(facts), links=links,
            fields=(_field("title", "標題 Title", row["title"]), _field("text", "內容 Text", row["content_summary"]))))
    return made, max(0, len(found) - ROWS_MAX)


def _evidence(session: Session, project_id: str) -> Record:
    values = {"p": project_id, "limit": ROWS_MAX}
    results = rows(session, """
        SELECT c.candidate_id, c.verification_status, c.candidate_digest, d.decision, d.decided_at, r.title
        FROM result_acceptance_candidates c JOIN control_work_requests r ON r.id = c.request_id
        LEFT JOIN result_acceptance_decisions d ON d.candidate_id = c.candidate_id
        WHERE c.project_id = CAST(:p AS uuid) ORDER BY c.created_at DESC, c.candidate_id LIMIT :limit""", values
        ) if relation_visible(session, "result_acceptance_candidates") else []
    files = rows(session, """
        SELECT artifact_type AS kind, canonical_path AS path, sha256, created_at FROM memory_artifacts
        WHERE project_id = CAST(:p AS uuid) UNION ALL
        SELECT artifact_type, path, sha256, created_at FROM worker_job_artifacts WHERE project_id = CAST(:p AS uuid)
        ORDER BY created_at DESC, sha256 LIMIT :limit""", values)
    items = [f"結果 Result: {_title(row['title'])}, {row['decision'] or 'WAITING'}, {row['verification_status']}, "
             f"sha256 {row['candidate_digest']}" for row in results]
    items += [f"檔案 File: {row['kind']}, {source_label('file:' + str(row['path']))[6:]}, sha256 {str(row['sha256']).lower()}, "
              f"{_day(row['created_at'])}" for row in files]
    return Record(key=f"evidence:{project_id}", kind="evidence", folder="", title="證據清單 Evidence index",
                  items=tuple(items) or ("沒有證據 No evidence",))


def _documents(project_id: str, index: DocumentIndex, ceiling: DataClassification) -> tuple[Record, int]:
    shown = [row for row in index.documents if ceiling.permits(parse_classification(row["classification"]))]
    items = [f"{_title(row['title'])}, {row['classification']}, {row['version_count']} 版 versions, id {row['id']}" for row in shown]
    if index.unavailable:
        items = [f"無法讀取 Not available: {index.unavailable}"]
    return Record(key=f"documents:{project_id}", kind="documents", folder="", title="文件清單 Documents index",
                  items=tuple(items) or ("沒有文件 No documents",)), index.total - len(shown)


def _home(project_id: str, name: str, level: DataClassification, records: Sequence[Record]) -> Record:
    linked = tuple(NoteLink(record.kind, record.key) for record in records if record.kind != "task")
    return Record(key=f"project:{project_id}", kind="project", folder="", title=_title(name),
                  facts=(("機密等級 Classification", level.value),), links=linked)


def read_project(session: Session, project_id: str, ceiling: DataClassification, index: DocumentIndex) -> Snapshot:
    project = require_uuid(project_id)
    found = rows(session, "SELECT name, classification FROM projects WHERE id = CAST(:p AS uuid)", {"p": project})
    if not found:
        raise ProductControlError("PROJECT_NOT_FOUND", 404)
    level = parse_classification(found[0]["classification"])
    if not ceiling.permits(level):
        raise ProductControlError("VAULT_PROJECT_ABOVE_CEILING", 403)
    work = _work(session, project)
    decided, old_decisions = _decisions(session, project)
    remembered, more_memory = _memory(session, project)
    documents, hidden = _documents(project, index, ceiling)
    listed = [*work, *decided, *remembered, _evidence(session, project), documents]
    name = str(found[0]["name"])
    records = [_home(project, name, level, listed), *listed]
    return Snapshot(project_id=project, folder=folder_name(_title(name), project),
                    records=tuple(_known_links(records)),
                    left_out={"documents": hidden, "memory": more_memory, "decisions": old_decisions})


def _known_links(records: Sequence[Record]) -> list[Record]:
    """A link to something that has no note (an archived task, a replaced memory) says so instead of naming a bare id."""
    keys = {record.key for record in records}
    return [replace(record, links=tuple(link if link.key in keys else NoteLink(f"{link.label} (沒有筆記 no note)", link.key)
                                        for link in record.links)) for record in records]
