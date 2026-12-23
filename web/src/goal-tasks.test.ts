// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { dependencyChoices, descendants, durationText, goalReady, goalText, moveTarget, taskForm, taskRows, taskText } from "./goal-tasks";
import type { Task } from "./work-types";

function task(id: string, parent: string | null, position: number, change: Partial<Task> = {}): Task {
  return { id, parent_id: parent, position, title: id, description: "", acceptance_criteria: [], work_kind: "CHECK_LINKS", revision: 1, reported_done_at: null, archived_at: null,
    state: "READY", source: "DEPENDENCIES", waiting_for: [], waiting_outside: [], subtasks: 0, subtasks_done: 0, run: null, depends_on: [],
    start_date: null, due_date: null, priority: "NORMAL", milestone_id: null, owner_label: "", ...change };
}

const tasks = [task("b", null, 1), task("a", null, 0), task("a2", "a", 1), task("a1", "a", 0), task("c", null, 2, { depends_on: ["a"] })];

describe("task tree", () => {
  it("lists the rows in order and hides the children of a collapsed task", () => {
    expect(taskRows(tasks, new Set()).map((row) => `${row.depth}${row.task.id}`)).toEqual(["0a", "1a1", "1a2", "0b", "0c"]);
    expect(taskRows(tasks, new Set(["a"])).map((row) => row.task.id)).toEqual(["a", "b", "c"]);
    expect([...descendants(tasks, "a")].sort()).toEqual(["a", "a1", "a2"]);
  });

  it("works out where each move goes, and null where there is nowhere", () => {
    const [b, a, a2, a1] = tasks;
    expect(moveTarget(tasks, a, "up")).toBeNull();
    expect(moveTarget(tasks, b, "up")).toEqual({ parentId: null, position: 0 });
    expect(moveTarget(tasks, b, "in")).toEqual({ parentId: "a", position: 2 });
    expect(moveTarget(tasks, a2, "out")).toEqual({ parentId: null, position: 1 });
    expect(moveTarget(tasks, a1, "down")).toEqual({ parentId: "a", position: 1 });
    expect(moveTarget(tasks, a, "out")).toBeNull();
  });

  it("offers no dependency on itself, its family, or one it already has", () => {
    expect(dependencyChoices(tasks, tasks[2]).map((item) => item.id)).toEqual(["b", "a1", "c"]);
    expect(dependencyChoices(tasks, tasks[4]).map((item) => item.id)).toEqual(["b", "a2", "a1"]);
  });
});

describe("forms", () => {
  it("turns lines into lists and needs a goal, an outcome and a criterion", () => {
    const form = { objective: " Tidy ", outcomes: "one\n\n two ", criteria: "", constraints: "" };
    expect(goalText(form).desired_outcomes).toEqual(["one", "two"]);
    expect(goalReady(form)).toBe(false);
    expect(goalReady({ ...form, criteria: "ok" })).toBe(true);
  });

  it("keeps a manual task manual", () => {
    expect(taskText(taskForm(task("x", null, 0, { work_kind: null }))).work_kind).toBeNull();
    const planning = { start_date: null, due_date: "2026-12-24", priority: "HIGH", milestone_id: "m", owner_label: "A" } as const;
    expect(taskText(taskForm(task("x", null, 0, planning))).planning).toEqual(planning);
  });

  it("shows a duration, or a dash when there is none", () => {
    expect([durationText(3725), durationText(0), durationText(null)]).toEqual(["1:02:05", "0:00:00", "—"]);
  });
});
