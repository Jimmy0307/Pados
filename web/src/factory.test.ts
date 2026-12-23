// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { planEdit, planForm, planReady, renamed, type FactoryPlan } from "./factory-api";
import { chosenTasks, kindNeedsMore, rowsReady, suggestionRows, type Suggestions } from "./task-suggestions";
import type { WorkKindView } from "./work-kinds";

const plan: FactoryPlan = {
  goal: "Tidy", repository: "repo", base: "a".repeat(40), classification: "PUBLIC", max_repairs: 2, max_agent_calls: 12,
  checks: [{ name: "unit", argv: ["python", "-c", "print(1)\nprint(2)"], timeout_seconds: 60 }],
  tasks: [{ task_id: "one", objective: "Do one", depends_on: [], paths: ["src/a.py"], checks: ["unit"], risk: "LOW", worker: "CODEX", reviewer: "CLAUDE_CODE" },
    { task_id: "two", objective: "Do two", depends_on: ["one"], paths: ["src/b.py"], checks: ["unit"], risk: "LOW", worker: "CODEX" }],
};

describe("the plan form", () => {
  it("sends an untouched plan back as it was, an argument with a line break included", () => {
    const { repository: _r, base: _b, classification: _c, ...rest } = plan;
    expect(planEdit(planForm(plan), plan)).toEqual({ ...rest, tasks: plan.tasks.map(({ reviewer: _w, ...task }) => task) });
  });

  it("takes one argument per line, spaces inside kept", () => {
    const form = planForm(plan);
    const edited = planEdit({ ...form, checks: [{ ...form.checks[0], argv: "python\n-m\npytest -q" }] }, plan);
    expect(edited.checks[0].argv).toEqual(["python", "-m", "pytest -q"]);
  });

  it("follows a renamed task and check", () => {
    const form = planForm(plan);
    expect(renamed(form, "depends_on", "one", "first")[1].depends_on).toEqual(["first"]);
    expect(renamed(form, "checks", "unit", "tests")[0].checks).toEqual(["tests"]);
  });

  it("names nothing that is gone and is ready only when complete", () => {
    const form = planForm(plan);
    expect(planReady(form)).toBe(true);
    expect(planEdit({ ...form, tasks: [form.tasks[1]] }, plan).tasks[0].depends_on).toEqual([]);
    for (const broken of [{ goal: " " }, { tasks: [] }, { checks: [] }, { calls: "0" }, { repairs: "x" }, { tasks: [{ ...form.tasks[0], paths: "\n" }] }, { tasks: [{ ...form.tasks[0], task_id: "Bad Id" }] }])
      expect(planReady({ ...form, ...broken })).toBe(false);
  });
});

const kind = (id: string, change: Partial<WorkKindView> = {}): WorkKindView => ({ id, version: "1", label: { zh: id, en: id }, help: { zh: "", en: "" }, runs: "TOOL", acceptable: true, inputs: [], outputs: [], refusal: null, ...change });
const KINDS = [kind("CHECK_LINKS"), kind("REPORT", { inputs: [{ name: "source", kind: "TEXT", label: { zh: "", en: "" }, maximum: 10, help: null, required: true, formats: [], choices: [], columns: [] }] }), kind("OFF", { refusal: "LOCAL_MODEL_NOT_READY" })];
const found: Suggestions = { authority: "DRAFT_OF_A_MODEL", model: "m", dependencies_left_out: 0, tasks: [
  { key: "a", title: " Check ", description: "", work_kind: "CHECK_LINKS", depends_on: [] }, { key: "b", title: "Report", description: "", work_kind: "REPORT", depends_on: ["a"] }] };

describe("suggested tasks", () => {
  it("are not chosen by the page", () => {
    const rows = suggestionRows(found);
    expect(rows.some((row) => row.chosen)).toBe(false);
    expect(rowsReady(rows)).toBe(false);
  });

  it("are sent only when chosen, without a dependency on a row that stays behind", () => {
    const rows = suggestionRows(found).map((row) => ({ ...row, chosen: row.key === "b" }));
    expect(chosenTasks(rows, KINDS)).toEqual([{ key: "b", title: "Report", description: "", work_kind: null, depends_on: [] }]);
    expect(chosenTasks(rows.map((row) => ({ ...row, chosen: true })), KINDS).map((row) => [row.title, row.work_kind, row.depends_on])).toEqual([["Check", "CHECK_LINKS", []], ["Report", null, ["a"]]]);
  });

  it("lose a kind that needs inputs or cannot run", () => {
    expect([null, "CHECK_LINKS", "REPORT", "OFF", "GONE"].map((id) => kindNeedsMore(KINDS, id))).toEqual([false, false, true, true, true]);
  });
});
