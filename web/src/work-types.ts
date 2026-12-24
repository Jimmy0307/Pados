// SPDX-License-Identifier: AGPL-3.0-only
// What the work routes answer (pados.work_management.routes). States, blocking and permitted actions are computed by the
// server; the pages show them and never derive them.
import type { GoalSchedule, ItemLink, Milestone, TaskPlanning } from "./planning-types";
import type { KindInputs, Label } from "./work-kinds";

export type GoalStatus = "DRAFT" | "ACTIVE" | "APPROVED" | "ACHIEVED" | "ABANDONED" | "SUPERSEDED" | string;
export type GoalText = { objective: string; desired_outcomes: string[]; success_criteria: string[]; constraints: string[] };
export type GoalVersion = GoalText & { id: string; version: number; status: GoalStatus; created_at?: string; confirmed_at?: string | null };
export type Goal = GoalText & {
  id: string; project_id: string; version_id: string; version: number; status: GoalStatus; content_hash: string; closed: boolean;
  created_at?: string; confirmed_at?: string | null; confirmed_version: number | null; versions: GoalVersion[];
};

/** An id of the server's kind registry (work-kinds.ts). */
export type WorkKind = string;
export type TaskState = "READY" | "BLOCKED" | "RUNNING" | "DONE" | "FAILED";
export type TaskSource = "DEPENDENCIES" | "EXECUTION" | "PERSON" | "SUBTASKS";
export type TaskRun = { plan_id: string; loop_id: string; step_sequence: number; step_status: string; loop_status: string; result: string | null; changed_after_run: boolean };
export type TaskText = { title: string; description: string; acceptance_criteria: string[]; work_kind: WorkKind | null; work_inputs?: KindInputs; planning?: TaskPlanning };
export type Task = Omit<TaskText, "planning"> & TaskPlanning & {
  id: string; parent_id: string | null; position: number; revision: number; reported_done_at: string | null; archived_at: string | null;
  state: TaskState; source: TaskSource; waiting_for: string[]; waiting_outside: string[]; subtasks: number; subtasks_done: number; run: TaskRun | null; depends_on: string[];
};
export type ArchivedTask = Pick<Task, "id" | "parent_id" | "title" | "revision" | "archived_at">;

export type PlanStep = { sequence: number; task_id: string; title: string; description?: string; work_kind: WorkKind; kind_label?: Label | null; status?: string | null };
export type LeftOut = { task_id: string; title: string; reason: string; waiting_for: string[] };
export type PlanPreview = { steps: PlanStep[]; left_out: LeftOut[]; text?: string; digest: string; can_submit: boolean; refusal: string | null; differs_from_plan: boolean | null };
export type PlanState = "WAITING_APPROVAL" | "APPROVED" | "APPROVAL_EXPIRED" | "REJECTED" | "RUNNING" | "FINISHED" | "REPLACED" | string;
export type GoalPlan = {
  id: string; version: number; goal_version: number; state: PlanState; created_at?: string; steps: PlanStep[]; left_out: LeftOut[]; text?: string | null;
  approval: { id: string; status: string; version: number; expires_at: string | null; proposal_summary?: string | null };
  loop_id: string | null; loop_status: string | null; result: string | null;
};
export type GoalEvent = { sequence_number: number; event_type: string; event_time?: string; payload: Record<string, unknown> };
/** Counted by the server from the computed task states and the recorded result decisions. */
export type GoalProgress = { tasks: number; tasks_done: number; tasks_failed: number; results_accepted: number; results_waiting: number; runs_open: number };
export type GoalOutcome = "ACHIEVED" | "PARTIALLY_ACHIEVED";
export type GoalPage = {
  progress?: GoalProgress; goal: Goal; tasks: Task[]; archived_tasks: ArchivedTask[]; plans: GoalPlan[]; preview: PlanPreview; model_ready: boolean | null; history: GoalEvent[];
  schedule: GoalSchedule; milestones: Milestone[]; links: ItemLink[];
};

export type MapTask = Pick<Task, "id" | "parent_id" | "title" | "state" | "source" | "waiting_for" | "waiting_outside" | "depends_on" | "work_kind" | "revision" | "run">;
export type GoalMapData = { project_id: string; goals: Array<{ id: string; objective: string; status: GoalStatus; version: number; tasks: MapTask[]; links: ItemLink[] }>; closed_goals: number; truncated: boolean };

export type RequestState = "WAITING_APPROVAL" | "APPROVED" | "APPROVAL_EXPIRED" | "REFUSED" | "NO_APPROVAL" | "STARTED" | "NOT_RUNNABLE" | "DRAFT" | "DISMISSED";
/** A task sent from the Remote console: words without a kind of work. ``continued_by`` is the request made from it. */
export type RemoteDraft = { written_by: string; priority: string; deadline: string | null; attachments: number; continued_by: string | null; dismissed: boolean };
/** One work request as the server knows it: enough to approve, start, ask again or repeat it from any page. */
export type RequestRun = {
  id: string; project_id: string; project_name: string; /** The goal whose plan this request is. */ goal_id?: string | null; title: string; text: string | null; created_at?: string; state: RequestState;
  step: { work_kind: WorkKind; command_id: string | null; inputs: KindInputs; input_lines: string[]; draft: boolean } | null;
  approval: { id: string; status: string; version: number; expires_at: string | null; proposal_summary: string } | null;
  loop_id: string | null; loop_status: string | null;
  remote?: RemoteDraft | null; draft_id?: string | null;
};

export type RunAction = { id: string; method: "POST"; path: string; authority: "SESSION" | "CONTROL_TOKEN" };
export type RunRow = {
  kind: "LOOP" | "JOB"; id: string; project_id: string; project_name: string; objective: string; status: string; goal_id?: string | null; request_id?: string | null;
  step: { sequence: number; title: string; status: string } | null; steps_total?: number; steps_passed?: number;
  created_at?: string; started_at?: string | null; completed_at?: string | null; elapsed_seconds: number | null; last_activity_at?: string | null;
  job_id: string | null; job_status: string | null; worker_type: string | null; stale: boolean; finished: boolean; code: string | null; reason: string | null; actions: RunAction[];
  /** What the server's step driver does with this run; null when the server does not step it. */
  driven?: { state: string; failures: number; code: string | null } | null;
};
/** The step driver of this server: OFF, NOT_STARTED, STOPPED, TROUBLE or WORKING. */
export type StepDriverView = { state: string; drives: boolean; workers: number; error: string | null; loops: Array<{ loop_id: string; state: string; failures: number; code: string | null; at: string }> };
export type RunsView = { loops: RunRow[]; jobs: RunRow[]; truncated: boolean; silent_after_seconds: number; driver?: StepDriverView | null };

export type FactoryDecision = { decision_id: string; task_id: string; kind: string; question: string; options: string[]; branch: string | null; commands: string[] };
export type FactoryTask = { task_id: string; objective: string; status: string; attempts: number; problem: string | null };
export type FactoryRun = {
  id: string; status: string; code?: string; goal?: string; repository?: string; classification?: string; branch?: string | null; agent_calls?: number;
  tasks: FactoryTask[]; tasks_done?: number; decisions: FactoryDecision[]; last_activity_at?: string; command?: string | null;
};
export type FactoryRunDetail = FactoryRun & { log: string; events: Array<{ at: string; event: string; task_id: string; detail: string }>; evidence: string[] };

export type DecisionPlace = "CONTROL_CENTER" | "SECURITY_KEY" | "TERMINAL" | "MEMORY_PAGE" | "RECOVERY" | "REQUEST_PAGE" | "NO_PAGE";
export type DecisionItem = {
  id: string; kind: "PLAN" | "APPROVAL" | "DRAFT" | "RESULT" | "FACTORY" | "RECOVERY" | "PROJECT"; where: DecisionPlace; project_id: string | null; project_name: string | null;
  goal_id: string | null; approval_id: string | null; request_id?: string | null; version?: number; created_at?: string; title: string; commands?: string[]; memory_id?: string; evidence: Record<string, unknown>;
};

export type RecoveryItem = {
  kind: "LOOP" | "JOB" | "PLAN" | "REQUEST" | "FACTORY"; request_id?: string | null; id: string; project_id: string | null; project_name?: string | null; objective: string; status: string; severity: "FAILED" | "BLOCKED" | "STALE" | "UNKNOWN";
  code: string; reason?: string | null; advice: string; goal_id?: string | null; last_activity_at?: string | null; step?: RunRow["step"]; job_id?: string | null; command?: string | null; actions: RunAction[];
};

export type SettingRow = {
  key: string; value: string | number | boolean | null; source: "ENVIRONMENT" | "OWNER_SETTINGS" | "DOTENV" | "DEFAULT"; editable: boolean;
  after_restart: string | number | boolean | null; minimum: number | null; maximum: number | null; choices: string[] | null;
};
export type SettingsHistory = { at: string; revision: number; key: string; before: string | null; after: string | null };
export type SettingsView = { revision: number; sections: Array<{ id: string; settings: SettingRow[] }>; history: SettingsHistory[]; restart_required: boolean };
