# SPDX-License-Identifier: AGPL-3.0-only
"""From an approved snapshot of steps to a started TaskLoop; shared by goal plans and single work requests.

A step is ``{sequence, title, description, work_kind, inputs, depends_on}``. ``subject`` is the exact authority a
person approves (one operation for each step), ``frozen_work`` is what the request stores of the typed inputs, and
``launch`` makes the task goal, task plan and loop from the same steps through the existing services, which check the
approval again. Nothing here approves.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.control.approval_subject import SUBJECT_KIND_WORK_ROUTE, SUBJECT_SCHEMA_VERSION
from pados.loop import service as loop_service
from pados.loop.schemas import LoopCreate, PlanStepCreate, StepType, StopPolicy, TaskGoalCreate, TaskPlanCreate
from pados.work_kinds import inputs, registry
from pados.work_kinds.contract import Runs, ToolRefused, WorkKind
from pados.work_kinds.inputs import REGISTERED
from pados.work_management.common import WorkRefused, rows
from pados.work_protocol.models import TaskEnvelope
from pados.worker import device_jobs
from pados.worker.schemas import CapabilityId, WorkerType

Step = Mapping[str, Any]
OUTCOME_CONTRACT = {"pados_capability_outcome": "pados.capability-outcome.v1"}
OWNER = "control-api"
# A read-only step may run once more after a failure; ``StopPolicy.max_attempts_per_step`` (2) bounds it.
FAILURE_POLICY = "retry_transient"
_MODEL = (CapabilityId.SUMMARIZE, WorkerType.OLLAMA)
_TOOL = (CapabilityId.RUN_STATIC_ANALYSIS, WorkerType.DETERMINISTIC_TOOL)


def kind_of(step: Step) -> WorkKind:
    found = registry.work_kind(str(step["work_kind"]))
    if found is None:
        raise WorkRefused("WORK_KIND_NOT_AVAILABLE", detail=str(step["work_kind"]))
    return found


def _authority(kind: WorkKind) -> tuple[CapabilityId, WorkerType]:
    return _MODEL if kind.runs is Runs.LOCAL_MODEL else _TOOL


def main_capability(steps: Sequence[Step]) -> CapabilityId:
    found = [_authority(kind_of(step))[0] for step in steps]
    return _TOOL[0] if _TOOL[0] in found else found[0]


def subject(project_id: str, request_id: str, steps: Sequence[Step]) -> dict[str, Any]:
    kinds = [kind_of(step) for step in steps]
    return {"kind": SUBJECT_KIND_WORK_ROUTE, "schema_version": SUBJECT_SCHEMA_VERSION, "project_id": project_id,
            "request_id": request_id, "scope_version_ref": None, "task_envelope_hash": None,
            "actor": {"surfaces": ["TASK_LOOP"], "worker_types": sorted({_authority(kind)[1].value for kind in kinds})},
            "operations": [{"step_sequence": step["sequence"], "capability_id": _authority(kind)[0].value,
                            "command_id": registry.command_id(kind), "max_risk_level": "LOW"}
                           for step, kind in zip(steps, kinds, strict=True)]}


def frozen_work(steps: Sequence[Step], *, text: str | None = None, own_text: Callable[[Step], str] | None = None) -> dict[str, Any] | None:
    """The typed inputs of the steps that have any; None keeps the stored body as it was before kinds existed.

    ``own_text`` makes the text a model step reads, for a request that does not hold the text of the plan.
    """
    frozen: dict[str, Any] = {}
    for step in steps:
        kind, values = kind_of(step), dict(step.get("inputs") or {})
        own = own_text(step) if own_text is not None and kind.runs is Runs.LOCAL_MODEL else None
        if kind.runs is not Runs.TOOL and not values and own is None:
            continue
        frozen[str(step["sequence"])] = {
            "kind": kind.kind_id, "kind_version": kind.version, "title": step["title"], "values": values,
            "text": own if own is not None else text if text is not None else step["description"], "digest": inputs.digest(kind.kind_id, values),
            **({"own_text": True} if own is not None else {})}
    return {"schema": inputs.SCHEMA, "steps": frozen} if frozen else None


def input_lines(step: Step, *, complete: bool = False) -> list[str]:
    """What a person reads about a step's inputs; ``complete`` for the text that holds the whole plan."""
    kind, values = kind_of(step), dict(step.get("inputs") or {})
    lines = inputs.summary(kind, values, complete=complete)
    if kind.runs is Runs.LOCAL_MODEL:
        lines += [f"The model reads only the beginning of: {title}" for title in inputs.left_out(values)]
    if kind.kind_id == registry.DESCRIBE:
        lines.append("No model is named here: when the step runs, PADOS takes a model on this computer that is authorized "
                     "for this project and known to see pictures. The result names it.")
    return lines


def fixed(session: Session, project_id: str, steps: Sequence[Step]) -> list[dict[str, Any]]:
    """The steps with what their kinds fix when an approval is asked for, such as the commit a project check runs on."""
    made, facts = [dict(step) for step in steps], {}
    for step in made:
        kind, values = kind_of(step), dict(step.get("inputs") or {})
        if kind.fixes is None or REGISTERED not in values:
            continue
        if kind.kind_id not in facts:
            found = rows(session, "SELECT root_path FROM projects WHERE id = CAST(:id AS uuid)", {"id": project_id})
            if not found:
                raise WorkRefused("PROJECT_NOT_FOUND", 404)
            try:
                facts[kind.kind_id] = dict(kind.fixes(Path(str(found[0]["root_path"]))))
            except ToolRefused as exc:
                raise WorkRefused(exc.code, detail=exc.where) from None
        named = {name: {**command, **facts[kind.kind_id]} for name, command in values[REGISTERED].items()}
        step["inputs"] = {**values, REGISTERED: named}
    return made


def device_notice(session: Session, settings: Any, project_id: str, request_id: str, steps: Sequence[Step]) -> str:
    """The end of the approval's summary: which other computers may get the text of a model step. Empty when none.
    A step with pictures never leaves this computer; beside other model steps the text says so."""
    asked = [kind.kind_id for step in steps if (kind := kind_of(step)).runs is Runs.LOCAL_MODEL]
    seeing = [kind_id for kind_id in asked if inputs.shows_pictures(kind_id)]
    if len(seeing) == len(asked):
        return ""
    found = device_jobs.notice(session, settings, project_id=project_id, request_id=request_id)
    return f"\nSteps with pictures stay on this computer. For the other model steps:{found}" if found and seeing else found


def bound_sequence(steps: Sequence[Step]) -> int | None:
    """The step that answers for the request's root goal: the last deterministic one. A model never does."""
    found = [int(step["sequence"]) for step in steps if kind_of(step).runs is not Runs.LOCAL_MODEL]
    return found[-1] if found else None


def _plan_step(step: Step, bound: int | None, root_goal_id: str) -> PlanStepCreate:
    kind = kind_of(step)
    capability, worker = _authority(kind)
    model = kind.runs is Runs.LOCAL_MODEL
    title = f"{registry.MODEL_TASK[kind.kind_id]}: {step['title']}" if model else str(step["title"])
    return PlanStepCreate(
        sequence=step["sequence"], product_goal_id=root_goal_id if step["sequence"] == bound else None,
        title=title[:200], description=step["description"], required_capability=capability,
        command_id=registry.command_id(kind), step_type=StepType.DRAFT if model else StepType.RUN_VALIDATION,
        preferred_worker_types=[worker], dependencies=step["depends_on"], timeout_seconds=kind.timeout_seconds,
        output_contract={} if model else OUTCOME_CONTRACT, failure_policy=FAILURE_POLICY)


def _root_goal(body: str) -> str:
    """The root goal id of the envelope the server captured with the request."""
    return str(TaskEnvelope.model_validate(json.loads(body)["task_envelope"]).normalized_goals[0].goal_id)


@dataclass(frozen=True)
class Launch:
    project_id: str
    request_id: str
    approval_id: str
    objective: str
    criteria: tuple[str, ...]
    steps: tuple[Step, ...]
    key: str


def _one_run_at_a_time(session: Session, plan: Launch) -> None:
    """A project has one unfinished loop (index ``ux_task_loops_one_mutable_per_project``); say which, before the index refuses.

    This is the only such check: a request, a goal, a schedule and a research step all start here. The project's row is
    locked, so two starts at the same moment are answered one after the other.
    """
    project = {"project": plan.project_id}
    rows(session, "SELECT id FROM projects WHERE id = CAST(:project AS uuid) FOR UPDATE", project)
    busy = rows(session, "SELECT id::text AS id FROM task_loops WHERE project_id = CAST(:project AS uuid) AND idempotency_key <> :key AND "
                     "status IN ('READY', 'RUNNING', 'VALIDATING', 'WAITING_HUMAN', 'PAUSED', 'FAILED_RECOVERABLE')",
                {**project, "key": plan.key})
    if busy:
        raise WorkRefused("PROJECT_HAS_ACTIVE_RUN", detail=str(busy[0]["id"]))


def launch(session: Session, plan: Launch, settings: Any) -> str:
    """Create and start the loop under the approval that is in force. The same key gives the same loop."""
    _one_run_at_a_time(session, plan)
    request = control_service.get_work_request(session, plan.request_id)
    root_goal, bound, count = _root_goal(str(request["body"])), bound_sequence(plan.steps), len(plan.steps)
    limits = StopPolicy(max_iterations=min(100, 2 * count + 4), max_execution_seconds=max(1800, 240 * count))
    goal = loop_service.create_task_goal(session, TaskGoalCreate(
        project_id=plan.project_id, request_id=plan.request_id, approval_id=plan.approval_id,
        objective=plan.objective, success_criteria=list(plan.criteria), idempotency_key=plan.key))
    task_plan = loop_service.create_task_plan(session, TaskPlanCreate(
        task_goal_id=str(goal["id"]), approval_id=plan.approval_id, stop_policy=limits, idempotency_key=plan.key,
        steps=[_plan_step(step, bound, root_goal) for step in plan.steps]), settings=settings)
    loop = loop_service.create_loop(session, LoopCreate(
        task_goal_id=str(goal["id"]), active_plan_id=str(task_plan["id"]), approval_id=plan.approval_id,
        max_iterations=limits.max_iterations, max_execution_seconds=limits.max_execution_seconds,
        idempotency_key=plan.key))
    loop_service.start_loop(session, str(loop["id"]), owner_instance=OWNER)
    return str(loop["id"])
