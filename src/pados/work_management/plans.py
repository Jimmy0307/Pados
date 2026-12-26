# SPDX-License-Identifier: AGPL-3.0-only
"""Turn a confirmed goal and its open tasks into one governed run.

``preview``  shows which tasks would run, in which order, and why others stay out. It writes nothing.
``submit``   freezes that preview: one captured work request, one PENDING WORK_ROUTE approval that names every step,
             and one immutable ``project_plans`` row holding the text of the goal and tasks. A plan that does not fit
             into the request is named there by goal version and digests, which ``start`` and every step check again.
             The person approves it on the existing approval route, never here.
``start``    needs that approval in force. It makes the task goal, task plan and TaskLoop from the frozen text (never
             from the tasks as they are now) and starts the loop. Steps run through the existing loop step route.

Editing a task after a plan was made does not touch the plan: the page shows that they differ, and a new plan revision
(a new request and a new approval) replaces the old one.

One step, the last deterministic one, is bound to the request's root goal, because a TaskPlan may bind a goal once. A local
model can not declare a goal met, so a run with only drafts has nothing to submit for acceptance.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control import work_request_capture
from pados.control.product_errors import require_uuid
from pados.control.schemas import WorkRequestCreate
from pados.project_goal import repository
from pados.project_goal.schemas import ProjectPlanCreate
from pados.project_goal.service import ProjectGoalService, ProjectPlanService
from pados.work_kinds import kept_plan, registry
from pados.work_management import launch, plan_text
from pados.work_management.common import GoalLineage, WorkRefused, load_goal, record, require_open, rows
from pados.work_management.graph import leaf_dependencies, waiting_outside, work_order
from pados.work_management.links import load_links, outside_waits
from pados.work_management.plan_records import OPEN_PLANS, SNAPSHOT_SCHEMA, close_plan, goal_plans, has_open_run
from pados.work_management.states import run_marks, task_states, text_hash
from pados.work_management.task_records import build_graph, load_dependencies, load_tasks

STEPS_MAX = 40


class PlanSubmit(BaseModel):
    expected_digest: str = Field(min_length=64, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=100)


def _why_left_out(task: dict[str, Any], missing: list[str], model_ready: bool | frozenset[str], held: bool) -> str | None:
    if task["work_kind"] is None:
        return "DONE_BY_A_PERSON"
    kind = registry.work_kind(str(task["work_kind"]))
    if kind is None:
        return "WORK_KIND_NOT_AVAILABLE"
    if (refusal := registry.model_refusal(kind, model_ready)) is not None:
        return refusal
    if held:
        return "WAITS_FOR_ANOTHER_GOAL"
    return "WAITS_FOR_A_TASK_LEFT_OUT" if missing else None


def build_preview(goal: GoalLineage, tasks: list[dict[str, Any]], edges: list[tuple[str, str]],
                  plans: list[dict[str, Any]], *, model_ready: bool | frozenset[str],
                  outside: Mapping[str, tuple[str, ...]] | None = None) -> dict[str, Any]:
    graph = build_graph(tasks, edges, outside)
    states = task_states(tasks, graph, run_marks(tasks, plans))
    by_id = {row["id"]: row for row in tasks}
    needs = leaf_dependencies(graph)
    steps: list[dict[str, Any]] = []
    left_out: list[dict[str, Any]] = []
    sequence_of: dict[str, int] = {}
    for item in work_order(graph):
        task = by_id[item]
        if states[item]["state"] == "DONE":
            continue
        missing = [other for other in needs[item] if states[other]["state"] != "DONE" and other not in sequence_of]
        reason = _why_left_out(task, missing, model_ready, bool(waiting_outside(graph, item)))
        if reason is not None:
            left_out.append({"task_id": item, "title": task["title"], "reason": reason, "waiting_for": missing})
            continue
        sequence_of[item] = len(steps) + 1
        steps.append({"sequence": len(steps) + 1, "task_id": item, "title": task["title"],
                      "description": task["description"], "acceptance_criteria": task["acceptance_criteria"],
                      "work_kind": task["work_kind"], "text_hash": text_hash(task),
                      **({"inputs": task["work_inputs"]} if task["work_inputs"] else {}),
                      "depends_on": [sequence_of[other] for other in needs[item] if other in sequence_of]})
    return {"steps": steps, "left_out": left_out, "digest": kept_plan.plan_digest(goal.current["content_hash"], steps)}


def _read(session: Session, goal: GoalLineage, *, model_ready: bool | frozenset[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    plans = goal_plans(session, goal)
    tasks = load_tasks(session, goal)
    found = build_preview(goal, tasks, load_dependencies(session, goal), plans, model_ready=model_ready,
                          outside=outside_waits(load_links(session, [goal]), tasks))
    try:
        steps = launch.fixed(session, goal.project_id, found["steps"])
    except WorkRefused as exc:
        return {**found, "not_fixed": exc}, plans
    return {**found, "steps": steps, "digest": kept_plan.plan_digest(goal.current["content_hash"], steps)}, plans


# What stands in the way, the one that a person can change first at the top. Other tasks only follow from these.
_REASONS = ("LOCAL_MODEL_NOT_READY", "NO_LOCAL_MODEL_SEES_PICTURES", "WORK_KIND_NOT_AVAILABLE", "WAITS_FOR_ANOTHER_GOAL")


def no_steps(left_out: list[dict[str, Any]]) -> WorkRefused:
    """Why PADOS can run none of the open tasks. "No task" is said only where there is no other reason."""
    code = next((reason for reason in _REASONS if any(item["reason"] == reason for item in left_out)), "PLAN_HAS_NO_STEPS")
    named = [str(item["title"]) for item in left_out if item["reason"] == code == "WORK_KIND_NOT_AVAILABLE"]
    return WorkRefused(code, detail=", ".join(named[:3]))


def _blocker(goal: GoalLineage, found: dict[str, Any], plans: list[dict[str, Any]]) -> WorkRefused | None:
    """The first thing that keeps this goal from being planned now."""
    if goal.closed:
        return WorkRefused("GOAL_IS_CLOSED")
    if goal.current["status"] == "DRAFT":
        return WorkRefused("GOAL_NOT_CONFIRMED")
    running = next((plan for plan in plans if has_open_run(plan)), None)
    if running is not None:
        return WorkRefused("GOAL_HAS_ACTIVE_RUN", detail=str(running["loop_id"]))
    if not found["steps"]:
        return no_steps(found["left_out"])
    if len(found["steps"]) > STEPS_MAX:
        return WorkRefused("PLAN_TOO_LARGE", detail=f"{len(found['steps'])}/{STEPS_MAX}")
    not_fixed: WorkRefused | None = found.get("not_fixed")
    return not_fixed


def preview(session: Session, project_id: str, goal_id: str, *, model_ready: bool | frozenset[str]) -> dict[str, Any]:
    goal = load_goal(session, project_id, goal_id)
    found, plans = _read(session, goal, model_ready=model_ready)
    blocked = _blocker(goal, found, plans)
    latest = next((plan for plan in plans if plan["status"] in OPEN_PLANS), None)
    return {"steps": found["steps"], "left_out": found["left_out"], "digest": found["digest"], "text": plan_text.full_text(goal, found["steps"]), "can_submit": blocked is None, "refusal": blocked.message if blocked else None,
            "differs_from_plan": None if latest is None else latest["task_graph"].get("digest") != found["digest"]}


# --- submit -----------------------------------------------------------------------------------------------------------
def submit(session: Session, project_id: str, goal_id: str, payload: PlanSubmit, *, scope_version: int | None,
           model_ready: bool | frozenset[str], settings: Any = None) -> dict[str, Any]:
    goal = load_goal(session, project_id, goal_id, lock=True)
    found, plans = _read(session, goal, model_ready=model_ready)
    replay = next((plan for plan in plans if plan["idempotency_key"] == payload.idempotency_key), None)
    if replay is not None:
        return {"plan_id": str(replay["id"])}
    refused = _blocker(goal, found, plans)
    if refused is not None:
        raise refused
    if found["digest"] != payload.expected_digest:
        raise WorkRefused("PLAN_CHANGED_SINCE_READ")
    previous = _retire_plans(session, goal, plans)
    version_id, key = str(goal.current["id"]), f"goal-plan:{goal.current['id']}:{payload.idempotency_key}"
    asked = plan_text.asked(goal, found["steps"], found["digest"])
    request = work_request_capture.create_captured_work_request(session, WorkRequestCreate(
        project_id=project_id, title=asked.title, body=asked.body, idempotency_key=key,
        requested_capability=launch.main_capability(found["steps"])), scope_version=scope_version,
        now=datetime.now(UTC), work=asked.work)
    devices = launch.device_notice(session, settings, project_id, str(request["id"]), found["steps"])
    summary = plan_text.summary(goal, found["steps"], found["digest"], devices)
    approval = control_service.create_approval(session, {
        "project_id": project_id, "proposal_summary": summary, "proposal_hash": None,
        "idempotency_key": key, "subject": launch.subject(project_id, str(request["id"]), found["steps"])})
    row = ProjectPlanService().create(session, ProjectPlanCreate(
        project_goal_id=version_id, planning_horizon="BOUNDED", strategy_summary=summary,
        task_graph={"schema": SNAPSHOT_SCHEMA, "digest": found["digest"], "steps": found["steps"],
                    "left_out": found["left_out"], "request_id": str(request["id"]),
                    "approval_id": str(approval["id"]), "text": asked.text,
                    **({"work": asked.kept} if asked.kept is not None else {})},
        dependency_graph={str(step["sequence"]): step["depends_on"] for step in found["steps"]},
        idempotency_key=payload.idempotency_key), supersedes_plan_id=previous)
    return {"plan_id": str(row["id"])}


def _retire_plans(session: Session, goal: GoalLineage, plans: list[dict[str, Any]]) -> str | None:
    """Close what the new plan replaces; returns the newest plan of the same goal version."""
    _settle(session, goal, plans)
    for plan in plans:
        if plan["status"] in OPEN_PLANS and not plan["loop_id"]:
            close_plan(session, goal, plan, "CANCELLED" if plan["status"] == "DRAFT" else "SUPERSEDED")
    same = [plan for plan in plans if str(plan["project_goal_id"]) == str(goal.current["id"])]
    return str(max(same, key=lambda plan: int(plan["version"]))["id"]) if same else None


def _settle(session: Session, goal: GoalLineage, plans: list[dict[str, Any]]) -> None:
    """A plan whose run ended gets the outcome of that run; one goal version may have one ACTIVE plan."""
    for plan in plans:
        if plan["status"] == "ACTIVE" and plan["loop_id"] and not has_open_run(plan):
            close_plan(session, goal, plan, "COMPLETED" if plan["loop_status"] == "COMPLETED" else "FAILED")


def withdraw(session: Session, project_id: str, goal_id: str, plan_id: str) -> None:
    goal = load_goal(session, project_id, goal_id, lock=True)
    plan = _plan(session, goal, plan_id)
    if plan["loop_id"]:
        raise WorkRefused("PLAN_ALREADY_STARTED", detail=str(plan["loop_id"]))
    if plan["status"] in OPEN_PLANS:
        close_plan(session, goal, plan, "CANCELLED")


# --- start ------------------------------------------------------------------------------------------------------------
def _plan(session: Session, goal: GoalLineage, plan_id: str) -> dict[str, Any]:
    wanted = require_uuid(plan_id)
    plan = next((row for row in goal_plans(session, goal) if str(row["id"]) == wanted), None)
    if plan is None:
        raise WorkRefused("PLAN_NOT_FOUND", 404)
    return plan


def _criteria(goal: dict[str, Any], steps: list[dict[str, Any]]) -> list[str]:
    return [*goal["success_criteria"], *(one for step in steps for one in step["acceptance_criteria"])][:20]


def _same_as_approved(session: Session, version: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """The kept plan is still the one that the approved request names by digest."""
    named = kept_plan.reference_in(str(control_service.get_work_request(session, str(snapshot["request_id"]))["body"]))
    if named is None:
        return
    try:
        kept_plan.content(named, snapshot, goal_hash=str(version["content_hash"]))
    except kept_plan.KeptPlanChanged as exc:
        raise WorkRefused(str(exc)) from None


def _launch(session: Session, goal: dict[str, Any], plan: dict[str, Any], settings: Any) -> str:
    snapshot = plan["task_graph"]
    return launch.launch(session, launch.Launch(
        project_id=str(goal["project_id"]), request_id=str(snapshot["request_id"]),
        approval_id=str(snapshot["approval_id"]), objective=str(goal["objective"]),
        criteria=tuple(_criteria(goal, snapshot["steps"])), steps=tuple(snapshot["steps"]),
        key=f"goal-plan:{plan['id']}"), settings)


def start(session: Session, project_id: str, goal_id: str, plan_id: str, *, settings: Any) -> dict[str, Any]:
    goal = load_goal(session, project_id, goal_id, lock=True)
    plan = _plan(session, goal, plan_id)
    if plan["loop_id"]:
        return {"loop_id": str(plan["loop_id"]), "replayed": True}
    require_open(goal)
    if plan["status"] not in OPEN_PLANS:
        raise WorkRefused("PLAN_IS_CLOSED")
    if plan["approval_status"] != "APPROVED":
        raise WorkRefused("PLAN_NOT_APPROVED")
    if plan["approval_expired"]:
        raise WorkRefused("APPROVAL_EXPIRED")
    plans = goal_plans(session, goal)
    if any(has_open_run(row) for row in plans):
        raise WorkRefused("GOAL_HAS_ACTIVE_RUN")
    _settle(session, goal, plans)
    version = next(row for row in goal.versions if str(row["id"]) == str(plan["project_goal_id"]))
    _same_as_approved(session, version, plan["task_graph"])
    ProjectPlanService().approve(session, str(plan["id"]), approval_id=str(plan["approval_ref"]),
                                 idempotency_key=f"plan-approved:{plan['id']}")
    loop_id = _launch(session, version, plan, settings)
    repository.transition(session, "project_plans", str(plan["id"]), "APPROVED", "ACTIVE")
    _activate(session, goal, version)
    record(session, goal, "PROJECT_PLAN_STARTED", {"plan_id": str(plan["id"]), "loop_id": loop_id},
           f"plan-started:{plan['id']}")
    return {"loop_id": loop_id, "replayed": False}


def _activate(session: Session, goal: GoalLineage, version: dict[str, Any]) -> None:
    """P6.11 allows one ACTIVE goal per project; another one that is active keeps that place."""
    # Two goals of one project that start at the same moment take turns here.
    rows(session, "SELECT id FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": goal.project_id})
    busy = rows(session, "SELECT id FROM project_goals WHERE project_id = CAST(:id AS uuid) AND status = 'ACTIVE'",
                {"id": goal.project_id})
    if version["status"] == "APPROVED" and not busy:
        ProjectGoalService().activate(session, str(version["id"]), project_id=goal.project_id,
                                      idempotency_key=f"goal-active:{version['id']}")


def plan_state(plan: dict[str, Any]) -> str:
    """One word for the person, derived from the records."""
    if plan["loop_id"]:
        return "RUNNING" if has_open_run(plan) else "FINISHED"
    if plan["status"] not in OPEN_PLANS:
        return "REPLACED"
    if plan["approval_expired"]:
        return "APPROVAL_EXPIRED"
    return {"PENDING": "WAITING_APPROVAL", "APPROVED": "APPROVED"}.get(str(plan["approval_status"]), "REJECTED")


def plan_view(goal: GoalLineage, plan: dict[str, Any]) -> dict[str, Any]:
    snapshot = plan["task_graph"]
    return {"id": str(plan["id"]), "version": int(plan["version"]),
            "goal_version": goal.number_of(str(plan["project_goal_id"])), "state": plan_state(plan),
            "status": plan["status"], "created_at": plan["created_at"], "digest": snapshot["digest"],
            "text": snapshot.get("text"),  # a plan from before this was kept has its text in the request
            "steps": [{**step, "status": plan["steps_state"].get(int(step["sequence"]))} for step in snapshot["steps"]],
            "left_out": snapshot["left_out"], "request_id": snapshot["request_id"],
            "approval": {"id": plan["approval_ref"], "status": plan["approval_status"],
                         "version": plan["approval_version"], "expires_at": plan["approval_expires_at"],
                         "proposal_summary": plan["approval_summary"]},
            "loop_id": plan["loop_id"], "loop_status": plan["loop_status"], "result": plan["result"]}
