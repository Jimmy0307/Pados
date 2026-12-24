// SPDX-License-Identifier: AGPL-3.0-only
// What the planning routes answer (pados.work_management.planning_routes). A day is "YYYY-MM-DD" without a time zone.
import type { GoalStatus, RunRow, TaskSource, TaskState, WorkKind } from "./work-types";

export type Priority = "LOW" | "NORMAL" | "HIGH" | "URGENT";
export const PRIORITIES: readonly Priority[] = ["URGENT", "HIGH", "NORMAL", "LOW"];
export type TaskPlanning = { start_date: string | null; due_date: string | null; priority: Priority; milestone_id: string | null; owner_label: string };
export type GoalSchedule = { start_date: string | null; due_date: string | null; revision: number };
export type Milestone = { id: string; title: string; due_date: string | null; revision: number; archived_at: string | null };

export type LinkRelation = "DEPENDS_ON" | "RELATED_TO";
/** ``withheld``: the other project has a higher classification, so only "finished or not" is told. */
export type ItemLink = {
  id: string; relation: LinkRelation; direction: "OUT" | "IN"; own_goal_id: string; own_task_id: string | null; finished: boolean; gone: boolean; withheld: boolean;
  project_id: string | null; project_name: string | null; goal_id: string | null; task_id: string | null; title: string | null; due_date: string | null;
};
export type LinkTarget = { relation: LinkRelation; task_id: string | null; to_project_id: string; to_goal_id: string; to_task_id: string | null };

export type Move = { action: "REPORT_DONE" | "WITHDRAW_REPORT" | null; reason: string | null };
export type Card = TaskPlanning & {
  id: string; goal_id: string; parent_id: string | null; title: string; state: TaskState; source: TaskSource; waiting_for: string[]; waiting_outside: string[]; depends_on: string[];
  work_kind: WorkKind | null; revision: number; subtasks: number; subtasks_done: number; moves: Partial<Record<TaskState, Move>>;
};
export type PlanningGoal = GoalSchedule & { id: string; objective: string; status: GoalStatus; progress: { done: number; total: number }; tasks: Card[] };
export type Conflict = { code: string; goal_id: string; task_id: string | null; other: string | null };
export type PlanningPage = {
  project: { id: string; name: string; status?: string }; states: TaskState[]; goals: PlanningGoal[]; milestones: Milestone[]; links: ItemLink[]; conflicts: Conflict[]; closed_goals: number; truncated: boolean;
};

export type Reason = { code: string; days?: number; count?: number };
export type TodayItem = {
  kind: "TASK" | "GOAL"; task_id: string | null; project_id: string; project_name: string; goal_id: string; goal_objective: string; title: string; state: string; due_date: string | null;
};
export type TodayDecision = { id: string; kind: string; where: string; title: string; project_id: string | null; project_name: string | null; goal_id: string | null; created_at?: string | null };
export type Suggestion = { rule: number; reasons: Reason[] } & ((Omit<TodayItem, "kind"> & { kind: "TASK" }) | (Omit<TodayDecision, "kind"> & { kind: "DECISION" }));
export type BlockedItem = TodayItem & { waiting_for: string[]; waiting_outside: Array<Pick<ItemLink, "withheld" | "title" | "project_name">> };
export type AcceptedResult = { id: string; project_id: string; project_name: string; objective: string; loop_id: string; accepted_at: string };
export type GoalProgress = { id: string; project_id: string; project_name: string; objective: string; status: GoalStatus; due_date: string | null; done: number; total: number; overdue: boolean };
/** How far a project is. ``quiet``: nothing was recorded in it for as many days as the page names. */
export type ProjectProgress = { id: string; name: string; last_activity_at: string; quiet_for_days: number; quiet: boolean; goals_open: number; goals_reached: number; tasks_done: number; tasks_total: number; overdue: number };
export type ProjectGoal = { id: string; objective: string; status: string; closed: boolean; due_date: string | null; done: number; total: number };
type DatedItem = { project_id: string; project_name: string; goal_id: string; task_id: string | null; title: string };
export type TooEarly = DatedItem & { due_date: string; other: { withheld: boolean; title: string | null; project_name: string | null; due_date: string | null } };
export type SameDay = { date: string; items: DatedItem[] };
export type DateConflicts = { too_early: TooEarly[]; same_day: SameDay[]; count: number; ahead_days: number };
export type TodayView = {
  today: string; soon_days: number; accepted_days: number; projects: number; counts: Record<"overdue" | "due_soon" | "running" | "blocked" | "decisions" | "accepted", number>;
  suggested: Suggestion[]; decisions: TodayDecision[]; overdue: TodayItem[]; due_soon: TodayItem[]; running: RunRow[]; blocked: BlockedItem[]; accepted: AcceptedResult[]; goals: GoalProgress[]; truncated: boolean;
  quiet_days: number; portfolio: ProjectProgress[]; conflicts: DateConflicts;
};

export const SEARCH_KINDS = ["projects", "goals", "tasks", "files", "documents", "results", "memory"] as const;
export type SearchKind = (typeof SEARCH_KINDS)[number];
export type SearchHit = { id: string; project_id: string; project_name: string; project_archived: boolean; title: string; status: string; goal_id?: string; loop_id?: string; path?: string };
type TextPlace = { id: string; project_id: string; project_name: string; project_archived: boolean; title: string; text: string; classification: string };
export type PassageText = TextPlace & { document_id: string; place: string; version: number; by: "WORDS" | "MEANING" };
export type MemoryText = TextPlace & { state: string; freshness: string; by: "WORDS" | "MEANING" };
export type TextAnswer = { query: string; ceiling: string; documents: PassageText[]; memories: MemoryText[]; memory_search: { mode: "HYBRID" | "KEYWORD"; reason: string | null }; withheld: { documents: number; projects: number }; more: string[]; not_reached: string[]; unavailable: { documents?: string } };
export type SearchAnswer = { query: string; groups: Record<SearchKind, SearchHit[]>; more: SearchKind[]; unavailable: Partial<Record<SearchKind, string>> };

export type PlanFile = Record<string, unknown>;
export type ImportedGoal = { objective: string; tasks: number; dependencies: number; tasks_without_kind?: number; same_name_exists: boolean };
export type ImportPreview = { goals: ImportedGoal[]; milestones_new: number; milestones_reused: number; digest: string; source_project: string; left_out: { links_to_other_goals: number; closed_goals: number } };
