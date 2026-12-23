// SPDX-License-Identifier: AGPL-3.0-only
// Pure helpers of the planning pages: days, the places on the timeline, the columns of the board. The states, the allowed
// moves and the conflicts come from the server; "overdue" is only the comparison of a due day with today.
import type { Card, Conflict, ItemLink, Milestone, PlanningGoal, PlanningPage } from "./planning-types";
import type { TaskState } from "./work-types";

const two = (value: number): string => String(value).padStart(2, "0");
/** The day where the person is, not the UTC day. */
export const localDay = (now: Date = new Date()): string => `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
/** Days since 1970, so that days can be counted without a time zone. */
export const dayNumber = (day: string): number => Math.round(Date.parse(`${day}T00:00:00Z`) / 86_400_000);
export const dayOf = (number: number): string => new Date(number * 86_400_000).toISOString().slice(0, 10);
export const isOverdue = (due: string | null | undefined, state: string, today: string): boolean => Boolean(due) && String(due) < today && state !== "DONE";

export type Column = { state: TaskState; cards: Card[] };
/** The cards of one goal, or of all. Those of a column are ordered by due day; the rest keeps the order of the goals. */
export function columnsOf(page: PlanningPage, goalId: string | null): Column[] {
  const cards = page.goals.filter((goal) => !goalId || goal.id === goalId).flatMap((goal) => goal.tasks);
  const day = (card: Card): string => card.due_date ?? "9999";
  return page.states.map((state) => ({ state, cards: cards.filter((card) => card.state === state).sort((a, b) => day(a).localeCompare(day(b))) }));
}

export type RowKind = "GOAL" | "MILESTONE" | "TASK";
export type TimelineRow = {
  id: string; kind: RowKind; title: string; goalId: string | null; taskId: string | null; depth: number; start: string | null; due: string | null; state: string; overdue: boolean; waitsFor: string[]; conflicts: Conflict[];
};

const rowId = (goalId: string, taskId: string | null): string => taskId ?? goalId;

function depthOf(card: Card, byId: ReadonlyMap<string, Card>): number {
  let depth = 1;
  for (let parent = card.parent_id; parent; parent = byId.get(parent)?.parent_id ?? null) depth += 1;
  return depth;
}

/** Stands for the name of an item that may not be told here. */
export const HIDDEN_NAME = "•••";
export const linkName = (link: Pick<ItemLink, "withheld" | "title" | "project_name">): string => link.withheld ? HIDDEN_NAME : `${link.title ?? ""} (${link.project_name ?? ""})`;

/** What an item waits for: its own dependencies, and its links to other goals. */
export function waitNames(page: Pick<PlanningPage, "links">, card: Pick<Card, "id" | "depends_on">, titles: ReadonlyMap<string, string>): string[] {
  const outside = page.links.filter((link) => link.relation === "DEPENDS_ON" && link.direction === "OUT" && link.own_task_id === card.id);
  return [...card.depends_on.map((id) => titles.get(id) ?? id), ...outside.map((link) => linkName(link))];
}

function goalRows(goal: PlanningGoal, page: PlanningPage, today: string): TimelineRow[] {
  const byId = new Map(goal.tasks.map((card) => [card.id, card]));
  const titles = new Map(goal.tasks.map((card) => [card.id, card.title]));
  const conflicts = (id: string): Conflict[] => page.conflicts.filter((item) => rowId(item.goal_id, item.task_id) === id);
  const finished = goal.progress.total > 0 && goal.progress.done === goal.progress.total;
  const own = page.links.filter((link) => link.relation === "DEPENDS_ON" && link.direction === "OUT" && link.own_goal_id === goal.id && !link.own_task_id);
  const state = finished ? "DONE" : "OPEN";
  return [{ id: goal.id, kind: "GOAL", title: goal.objective, goalId: goal.id, taskId: null, depth: 0, start: goal.start_date, due: goal.due_date, state, overdue: isOverdue(goal.due_date, state, today),
    waitsFor: own.map((link) => linkName(link)), conflicts: conflicts(goal.id) },
  ...goal.tasks.map((card): TimelineRow => ({ id: card.id, kind: "TASK", title: card.title, goalId: goal.id, taskId: card.id, depth: depthOf(card, byId), start: card.start_date, due: card.due_date, state: card.state,
    overdue: isOverdue(card.due_date, card.state, today), waitsFor: waitNames(page, card, titles), conflicts: conflicts(card.id) }))];
}

const milestoneRow = (row: Milestone): TimelineRow => ({ id: row.id, kind: "MILESTONE", title: row.title, goalId: null, taskId: null, depth: 0, start: null, due: row.due_date, state: "", overdue: false, waitsFor: [], conflicts: [] });

/** Milestones first, then every goal with its tasks in tree order. Without any day an item goes to ``undated``. */
export function timelineRows(page: PlanningPage, today: string): { dated: TimelineRow[]; undated: TimelineRow[] } {
  const rows = [...page.milestones.filter((row) => !row.archived_at).map(milestoneRow), ...page.goals.flatMap((goal) => goalRows(goal, page, today))];
  return { dated: rows.filter((row) => row.start || row.due), undated: rows.filter((row) => !row.start && !row.due) };
}

export type Scale = { first: number; days: number };
const PAD = 3;
/** The days the chart covers: everything dated and today, with a little room at both ends. */
export function scaleOf(rows: readonly TimelineRow[], today: string): Scale {
  const all = [today, ...rows.flatMap((row) => [row.start, row.due])].filter((day): day is string => Boolean(day)).map(dayNumber);
  const first = Math.min(...all) - PAD;
  return { first, days: Math.max(...all) + PAD - first + 1 };
}

/** The first and last day of the bar, counted from the start of the chart; an item with one day is one day long. */
export function barOf(row: Pick<TimelineRow, "start" | "due">, scale: Scale): { from: number; to: number } {
  const from = dayNumber(row.start ?? row.due ?? dayOf(scale.first)) - scale.first;
  return { from, to: dayNumber(row.due ?? row.start ?? dayOf(scale.first)) - scale.first };
}

export type Tick = { at: number; label: string };
/** A mark on the first day of each month, or on each Monday when the chart is short. */
export function ticksOf(scale: Scale): Tick[] {
  const days = Array.from({ length: scale.days }, (_, at) => ({ at, day: dayOf(scale.first + at) }));
  const wanted = scale.days > 70 ? days.filter(({ day }) => day.endsWith("-01")) : days.filter(({ day }) => new Date(`${day}T00:00:00Z`).getUTCDay() === 1);
  return wanted.map(({ at, day }) => ({ at, label: scale.days > 70 ? day.slice(0, 7) : day.slice(5) }));
}

/** From the needed item to the one that waits, for rows that are both on the chart. */
export function arrowsOf(page: PlanningPage, rows: readonly TimelineRow[]): Array<{ from: number; to: number }> {
  const place = new Map(rows.map((row, index) => [row.id, index]));
  const inside = page.goals.flatMap((goal) => goal.tasks.flatMap((card) => card.depends_on.map((needed) => ({ from: needed, to: card.id }))));
  const links = page.links.filter((link) => link.relation === "DEPENDS_ON" && link.direction === "OUT" && !link.withheld)
    .map((link) => ({ from: link.task_id ?? link.goal_id ?? "", to: link.own_task_id ?? link.own_goal_id }));
  return [...inside, ...links].flatMap(({ from, to }) => { const a = place.get(from), b = place.get(to); return a === undefined || b === undefined ? [] : [{ from: a, to: b }]; });
}

/** The parsed plan file, or null when the text is not a JSON object. The server checks everything else. */
export function readPlanFile(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text.replace(/^\ufeff/, ""));
    return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null;
  } catch {
    return null;
  }
}
