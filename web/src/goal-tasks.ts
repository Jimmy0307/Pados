// SPDX-License-Identifier: AGPL-3.0-only
// Pure helpers of the goal page: the order of the tree, where a move goes, the text of the forms. No state is decided here.
import type { Priority, TaskPlanning } from "./planning-types";
import { sentInputs, type KindInputs, type WorkKindView } from "./work-kinds";
import type { GoalText, Task, TaskText } from "./work-types";

export type TaskRow = { task: Task; depth: number };

export function siblings(tasks: readonly Task[], parentId: string | null): Task[] {
  return tasks.filter((task) => task.parent_id === parentId).sort((a, b) => a.position - b.position);
}

/** The visible rows of the tree; children of a collapsed task are left out. */
export function taskRows(tasks: readonly Task[], collapsed: ReadonlySet<string>): TaskRow[] {
  const children = new Map<string | null, Task[]>();
  for (const task of tasks) children.set(task.parent_id, [...(children.get(task.parent_id) ?? []), task]);
  const visit = (parentId: string | null, depth: number): TaskRow[] => [...(children.get(parentId) ?? [])]
    .sort((a, b) => a.position - b.position)
    .flatMap((task) => [{ task, depth }, ...(collapsed.has(task.id) ? [] : visit(task.id, depth + 1))]);
  return visit(null, 0);
}

export function descendants(tasks: readonly Task[], taskId: string): Set<string> {
  const found = new Set([taskId]);
  for (let before = 0; before !== found.size;) {
    before = found.size;
    for (const task of tasks) if (task.parent_id && found.has(task.parent_id)) found.add(task.id);
  }
  return found;
}

export type Move = { parentId: string | null; position: number };
export type MoveKind = "up" | "down" | "in" | "out";

/** Where the four move buttons put a task, or null when there is nowhere to go. The server checks the move again. */
export function moveTarget(tasks: readonly Task[], task: Task, kind: MoveKind): Move | null {
  const row = siblings(tasks, task.parent_id);
  const index = row.findIndex((item) => item.id === task.id);
  if (kind === "up") return index > 0 ? { parentId: task.parent_id, position: index - 1 } : null;
  if (kind === "down") return index < row.length - 1 ? { parentId: task.parent_id, position: index + 1 } : null;
  if (kind === "in") return index > 0 ? { parentId: row[index - 1].id, position: siblings(tasks, row[index - 1].id).length } : null;
  const parent = tasks.find((item) => item.id === task.parent_id);
  if (!parent) return null;
  return { parentId: parent.parent_id, position: siblings(tasks, parent.parent_id).findIndex((item) => item.id === parent.id) + 1 };
}

/** Tasks that may be chosen as a dependency: not the task itself, its parents, its subtasks, or one it already needs. */
export function dependencyChoices(tasks: readonly Task[], task: Task): Task[] {
  const below = descendants(tasks, task.id);
  const above = new Set<string>();
  for (let parent = task.parent_id; parent; parent = tasks.find((item) => item.id === parent)?.parent_id ?? null) above.add(parent);
  return tasks.filter((item) => !below.has(item.id) && !above.has(item.id) && !task.depends_on.includes(item.id));
}

export const linesOf = (text: string): string[] => text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
export const textOfLines = (lines: readonly string[]): string => lines.join("\n");

export type GoalForm = { objective: string; outcomes: string; criteria: string; constraints: string };
export const EMPTY_GOAL_FORM: GoalForm = { objective: "", outcomes: "", criteria: "", constraints: "" };
export const goalForm = (goal: GoalText): GoalForm => ({ objective: goal.objective, outcomes: textOfLines(goal.desired_outcomes), criteria: textOfLines(goal.success_criteria), constraints: textOfLines(goal.constraints) });
export const goalText = (form: GoalForm): GoalText => ({ objective: form.objective.trim(), desired_outcomes: linesOf(form.outcomes), success_criteria: linesOf(form.criteria), constraints: linesOf(form.constraints) });
export const goalReady = (form: GoalForm): boolean => { const text = goalText(form); return Boolean(text.objective && text.desired_outcomes.length && text.success_criteria.length); };

export type TaskForm = { title: string; description: string; criteria: string; kind: string; inputs: KindInputs; start: string; due: string; priority: Priority; milestone: string; owner: string };
export const EMPTY_TASK_FORM: TaskForm = { title: "", description: "", criteria: "", kind: "CHECK_LINKS", inputs: {}, start: "", due: "", priority: "NORMAL", milestone: "", owner: "" };
export const taskForm = (task: Omit<TaskText, "planning"> & TaskPlanning): TaskForm => ({ title: task.title, description: task.description, criteria: textOfLines(task.acceptance_criteria), kind: task.work_kind ?? "",
  inputs: task.work_inputs ?? {}, start: task.start_date ?? "", due: task.due_date ?? "", priority: task.priority, milestone: task.milestone_id ?? "", owner: task.owner_label });
export const taskText = (form: TaskForm, kinds: readonly WorkKindView[] = []): TaskText => ({
  title: form.title.trim(), description: form.description.trim(), acceptance_criteria: linesOf(form.criteria),
  work_kind: form.kind || null, work_inputs: form.kind ? sentInputs(kinds.find((kind) => kind.id === form.kind), form.inputs) : {},
  planning: { start_date: form.start || null, due_date: form.due || null, priority: form.priority, milestone_id: form.milestone || null, owner_label: form.owner.trim() },
});

export type Duration = { hours: number; minutes: number; seconds: number };
export function durationOf(seconds: number | null | undefined): Duration | null {
  if (seconds === null || seconds === undefined || seconds < 0) return null;
  return { hours: Math.floor(seconds / 3600), minutes: Math.floor((seconds % 3600) / 60), seconds: Math.floor(seconds % 60) };
}
export function durationText(seconds: number | null | undefined): string {
  const value = durationOf(seconds);
  if (!value) return "—";
  const two = (part: number): string => String(part).padStart(2, "0");
  return `${value.hours}:${two(value.minutes)}:${two(value.seconds)}`;
}
