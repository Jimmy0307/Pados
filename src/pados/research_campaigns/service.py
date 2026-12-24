# SPDX-License-Identifier: AGPL-3.0-only
"""Create a campaign, edit its dossier, ask for its next step, and show where it stands."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pados.research_campaigns import rules
from pados.research_campaigns.rules import Standing
from pados.work_kinds import inputs, registry
from pados.work_kinds.contract import WorkKind
from pados.work_kinds.registry import SUMMARY
from pados.work_management import goals, planning, request_runs, tasks
from pados.work_management.common import (
    GOVERNED,
    GoalLineage,
    WorkRefused,
    load_goal,
    record,
    rows,
)

TASK_KEY = "research-campaign:"
STEP_ASKED = "RESEARCH_STEP_ASKED"
LIST_MAX = 100
_FROM_GOAL = ("question", "criteria")
_WORDS = {
    "zh": ("研究報告", "一份報告，其中每個引用都對應到確切的文件版本", "每個假設都有足夠的引文，或報告中列出其缺口"),
    "en": ("Research report", "A report in which every citation leads to an exact document version",
           "Every hypothesis has enough quotes, or the report names its gap")}

_CAMPAIGNS = """
    SELECT t.id::text AS task_id, t.project_goal_id::text AS goal_id, t.work_inputs, t.revision, t.updated_at
    FROM project_task_drafts t
    WHERE t.project_id = CAST(:project AS uuid) AND t.idempotency_key LIKE 'research-campaign:%'
      AND t.work_kind = 'RESEARCH_REPORT' AND t.archived_at IS NULL"""
# A step counts against the budget while it can still run or once it has run; one that was refused does not.
_STEPS = """
    SELECT e.project_goal_id::text AS goal_id, e.payload_json->>'request_id' AS request_id, e.payload_json->>'kind' AS kind,
           e.payload_json->>'key' AS key, e.event_time AS asked_at, l.id::text AS loop_id, l.status AS loop_status,
           CASE WHEN l.id IS NOT NULL THEN 'STARTED'
                WHEN a.status IN ('PENDING','APPROVED') AND (a.expires_at IS NULL OR a.expires_at > now())
                  THEN CASE a.status WHEN 'PENDING' THEN 'WAITING_APPROVAL' ELSE 'APPROVED' END
                ELSE 'NOT_RUN' END AS state
    FROM project_goal_events e
    LEFT JOIN LATERAL (SELECT id, status FROM task_loops WHERE request_id::text = e.payload_json->>'request_id'
                       ORDER BY created_at DESC, id DESC LIMIT 1) l ON true
    LEFT JOIN LATERAL (SELECT status, expires_at FROM control_approvals WHERE project_id = e.project_id
                       AND subject_kind = 'WORK_ROUTE' AND subject_json->>'request_id' = e.payload_json->>'request_id'
                       ORDER BY (status IN ('PENDING','APPROVED')) DESC, created_at DESC, id DESC LIMIT 1) a ON true
    WHERE e.project_goal_id = ANY(CAST(:goals AS uuid[])) AND e.event_type = 'RESEARCH_STEP_ASKED'
    ORDER BY e.sequence_number DESC"""
_PLAN_RUNS = """
    SELECT count(*) AS n FROM project_plans p JOIN task_loops l ON l.request_id::text = p.task_graph->>'request_id'
    WHERE p.project_goal_id = ANY(CAST(:goals AS uuid[]))"""


class Dossier(BaseModel):
    """Checked by the fields of ``RESEARCH_REPORT``; only the shape is checked here."""

    hypotheses: list[dict[str, str]] = Field(max_length=20)
    documents: list[dict[str, Any]] = Field(max_length=20)
    evidence: list[dict[str, str]] = Field(default_factory=list, max_length=100)
    discussion: str = Field(default="", max_length=10_000)
    discussion_origin: str = Field(default="", max_length=20)
    budget_steps: str = Field(default=str(rules.STEPS_DEFAULT), max_length=4)
    enough_quotes: str = Field(default=str(rules.QUOTES_DEFAULT), max_length=4)
    language: str = Field(default="zh", max_length=5)


class CampaignCreate(Dossier):
    question: str = Field(max_length=10_000)
    criteria: list[str] = Field(default_factory=list, max_length=100)
    last_day: date | None = None
    idempotency_key: str = Field(min_length=1, max_length=60)


class CampaignEdit(Dossier):
    expected_revision: int = Field(gt=0)


class StepAsk(BaseModel):
    kind: str = Field(max_length=40)
    expected_revision: int = Field(gt=0)  # the dossier the person saw
    idempotency_key: str = Field(min_length=1, max_length=40)


def _values(payload: Dossier) -> dict[str, Any]:
    return {name: getattr(payload, name) for name in Dossier.model_fields}


def _report_kind() -> WorkKind:
    kind = registry.work_kind(rules.REPORT)
    if kind is None:
        raise WorkRefused("WORK_KIND_NOT_AVAILABLE", 503)
    return kind


def _refuse_twice(hypotheses: Sequence[Mapping[str, str]]) -> None:
    keys = [str(row.get("key", "")).strip() for row in hypotheses]
    if len(set(keys)) != len(keys):
        raise WorkRefused("RESEARCH_HYPOTHESIS_TWICE", 422)


def _criteria(lines: Sequence[str]) -> str:
    """The criteria as the steps get them; too long, and no step could ever run."""
    text = "\n".join(lines)
    if len(text) > next(field.maximum for field in _report_kind().inputs if field.name == "criteria"):
        raise WorkRefused("RESEARCH_CRITERIA_TOO_LONG", 422)
    return text


def create(session: Session, project_id: str, payload: CampaignCreate, bind: tasks.InputBinder | None) -> str:
    """The goal with its dates, and the task with the dossier, in one transaction. The person confirms the goal."""
    title, outcome, criterion = _WORDS["en" if payload.language == "en" else "zh"]
    _refuse_twice(payload.hypotheses)
    _criteria(payload.criteria)
    goal = goals.create_goal(session, project_id, goals.GoalCreate(
        objective=payload.question, desired_outcomes=[outcome], success_criteria=[criterion], constraints=payload.criteria,
        idempotency_key=f"research:{payload.idempotency_key}"))
    dates = planning.schedules(session, [goal.root_id])[goal.root_id]
    if payload.last_day is not None and dates["revision"] == 0:
        planning.schedule_goal(session, project_id, goal.root_id, planning.GoalSchedule(
            due_date=payload.last_day, expected_revision=0))
    tasks.create_task(session, project_id, goal.root_id, tasks.TaskCreate(
        title=title, work_kind=rules.REPORT, work_inputs=_values(payload),
        idempotency_key=f"{TASK_KEY}{payload.idempotency_key}"), bind)
    return goal.root_id


def edit(session: Session, project_id: str, goal_id: str, payload: CampaignEdit, bind: tasks.InputBinder | None) -> str:
    _refuse_twice(payload.hypotheses)
    found = _campaign(session, project_id, load_goal(session, project_id, goal_id, lock=True))
    row = next(item for item in tasks.load_tasks(session, found.goal) if item["id"] == found.task["task_id"])
    tasks.edit_task(session, project_id, found.goal.root_id, row["id"], tasks.TaskEdit(
        title=row["title"], description=row["description"], acceptance_criteria=row["acceptance_criteria"],
        work_kind=rules.REPORT, work_inputs=_values(payload), expected_revision=payload.expected_revision), bind)
    return found.goal.root_id


# --- where it stands --------------------------------------------------------------------------------------------------
class _Campaign:
    def __init__(self, goal: GoalLineage, task: Mapping[str, Any], steps: list[dict[str, Any]], plan_runs: int,
                 dates: Mapping[str, Any]) -> None:
        self.goal, self.task, self.steps, self.plan_runs, self.dates = goal, task, steps, plan_runs, dates

    def standing(self, model_ready: bool) -> Standing:
        states = [step["state"] for step in self.steps]
        return Standing(confirmed=self.goal.current["status"] in GOVERNED, closed=self.goal.closed,
                        last_day=self.dates["due_date"], used=self.plan_runs + sum(item != "NOT_RUN" for item in states),
                        waiting=any(item in {"WAITING_APPROVAL", "APPROVED"} for item in states),
                        model_ready=model_ready, dossier=self.task["work_inputs"])


def _campaign(session: Session, project_id: str, goal: GoalLineage) -> _Campaign:
    found = rows(session, _CAMPAIGNS + " AND t.project_goal_id = CAST(:goal AS uuid) ORDER BY t.created_at LIMIT 1",
                 {"project": project_id, "goal": goal.root_id})
    if not found:
        raise WorkRefused("RESEARCH_NOT_FOUND", 404)
    versions = [str(row["id"]) for row in goal.versions]
    return _Campaign(goal, found[0], rows(session, _STEPS, {"goals": [goal.root_id]}),
                     int(rows(session, _PLAN_RUNS, {"goals": versions})[0]["n"]),
                     planning.schedules(session, [goal.root_id])[goal.root_id])


def _today() -> date:
    return datetime.now(UTC).astimezone().date()


def _view(found: _Campaign, model_ready: bool, *, whole: bool) -> dict[str, Any]:
    goal, standing = found.goal, found.standing(model_ready)
    current, dossier = goal.current, found.task["work_inputs"]
    evidence = dossier.get("evidence") or []
    view = {"goal_id": goal.root_id, "project_id": goal.project_id, "question": current["objective"],
            "criteria": list(current["constraints_json"]), "status": current["status"], "closed": standing.closed,
            "confirmed": standing.confirmed, "content_hash": current["content_hash"], "last_day": standing.last_day,
            "used": standing.used, "budget": standing.budget, "enough": standing.enough,
            "hypotheses": len(dossier["hypotheses"]), "documents": len(dossier["documents"]), "evidence": len(evidence),
            "updated_at": found.task["updated_at"]}
    if not whole:
        return view
    return {**view, "revision": found.task["revision"],
            "dossier": {name: value for name, value in dossier.items() if name not in _FROM_GOAL},
            "judged": {row["key"]: rules.judged(evidence, row["key"]) for row in dossier["hypotheses"]},
            "steps": [{key: step[key] for key in ("request_id", "kind", "asked_at", "state", "loop_id", "loop_status")}
                      for step in found.steps],
            "refusals": {kind: rules.refusal(kind, standing, _today()) for kind in rules.STEPS}}


def view(session: Session, project_id: str, goal_id: str, *, model_ready: bool) -> dict[str, Any]:
    return _view(_campaign(session, project_id, load_goal(session, project_id, goal_id)), model_ready, whole=True)


def list_campaigns(session: Session, project_id: str) -> list[dict[str, Any]]:
    found = rows(session, _CAMPAIGNS + f" ORDER BY t.updated_at DESC, t.id LIMIT {LIST_MAX}", {"project": project_id})
    return [_view(_campaign(session, project_id, load_goal(session, project_id, row["goal_id"])), False, whole=False)
            for row in found]


# --- the next step ----------------------------------------------------------------------------------------------------
def _evidence_text(dossier: Mapping[str, Any], question: str) -> str:
    """What the local model gets for its draft: the question and the judged quotes, as many as fit."""
    judged = [(number, row) for number, row in enumerate(dossier.get("evidence") or [], start=1) if row["stance"] != "OPEN"]
    text = f"Question: {question}\nWrite a short discussion. Keep the marks such as [E1] after what they support."
    for place, (number, row) in enumerate(judged):
        line = f"\n[E{number}] ({row['stance']} {row['hypothesis']}) {' '.join(row['quote'].split())}"
        if len(text) + len(line) > request_runs.TEXT_MAX - 60:
            return f"{text}\n({len(judged) - place} more quotes did not fit.)"
        text += line
    return text


def _step_inputs(kind: WorkKind, found: _Campaign) -> dict[str, Any]:
    """The dossier as it stands, cut to the fields of the kind; question and criteria come from the confirmed goal."""
    current = found.goal.current
    chosen = {**inputs.raw_values(_report_kind(), found.task["work_inputs"]), "question": current["objective"],
              "criteria": _criteria(current["constraints_json"])}
    names = {field.name for field in kind.inputs} if kind.kind_id != SUMMARY else set()
    return {name: value for name, value in chosen.items() if name in names}


def ask_step(session: Session, project_id: str, goal_id: str, payload: StepAsk, *, scope_version: int | None,
             model_ready: bool, bind: tasks.InputBinder | None, settings: Any = None) -> dict[str, Any]:
    """An ordinary work request for the dossier the person saw. The goal is locked, so steps can not pass the budget.

    A draft stays here, so its approval names no other computer: its text holds quotes, and a quote does not say how
    strict the document is that it came from."""
    found = _campaign(session, project_id, load_goal(session, project_id, goal_id, lock=True))
    known = next((step for step in found.steps if step["key"] == payload.idempotency_key), None)
    if known is not None:
        if known["kind"] != payload.kind:
            raise WorkRefused("RESEARCH_STEP_KEY_CONFLICT")
        return request_runs.view(session, known["request_id"])
    kind = registry.work_kind(payload.kind) if payload.kind in rules.STEPS else None
    if kind is None:
        raise WorkRefused("WORK_KIND_NOT_AVAILABLE", 422)
    if int(found.task["revision"]) != payload.expected_revision:
        raise WorkRefused("TASK_CHANGED_SINCE_READ")
    code = rules.refusal(kind.kind_id, found.standing(model_ready), _today())
    if code is not None:
        raise WorkRefused(code)
    question = str(found.goal.current["objective"])
    made = request_runs.ask(session, project_id, request_runs.WorkAsk(
        title=f"{kind.label.en if found.task['work_inputs'].get('language') == 'en' else kind.label.zh}: {question}"[:300],
        text=_evidence_text(found.task["work_inputs"], question) if kind.kind_id == SUMMARY else question,
        work_kind=kind.kind_id, inputs=_step_inputs(kind, found),
        idempotency_key=f"research:{found.goal.root_id}:{payload.idempotency_key}"[:100]),
        scope_version=scope_version, model_ready=model_ready, bind=bind, settings=settings, stays_here=True)
    record(session, found.goal, STEP_ASKED, {"request_id": made["id"], "kind": kind.kind_id, "key": payload.idempotency_key,
                                             "dossier_revision": found.task["revision"]}, f"research-step:{made['id']}")
    return made
