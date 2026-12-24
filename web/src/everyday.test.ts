// SPDX-License-Identifier: AGPL-3.0-only
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { translate, type Translate } from "./i18n";
import { openHit, type SearchOpen } from "./search-page";
import type { ProjectProgress, SearchHit, TodayView } from "./planning-types";
import { moved, ProjectFacts, summaryLines } from "./today-projects";

const en: Translate = (key, params) => translate("en", key, params);
const project = (name: string, change: Partial<ProjectProgress> = {}): ProjectProgress => ({ id: name, name, last_activity_at: "2026-12-01T08:00:00Z", quiet_for_days: 0, quiet: false,
  goals_open: 1, goals_reached: 0, tasks_done: 1, tasks_total: 4, overdue: 0, ...change });
const view = (portfolio: ProjectProgress[], change: Partial<TodayView> = {}): TodayView => ({ today: "2026-12-24", soon_days: 7, accepted_days: 14, projects: portfolio.length, truncated: false,
  counts: { decisions: 0, overdue: 0, due_soon: 0, running: 0, blocked: 0, accepted: 0 }, suggested: [], decisions: [], overdue: [], due_soon: [], running: [], blocked: [], accepted: [], goals: [],
  quiet_days: 14, portfolio, conflicts: { too_early: [], same_day: [], count: 0, ahead_days: 60 }, ...change } as TodayView);

describe("the written summary of Today", () => {
  it("says only what was counted, and leaves out what is zero", () => {
    expect(summaryLines(en, view([project("A"), project("B", { tasks_done: 3 })]))).toEqual(["Active projects: 2, open goals: 2, tasks done: 4 of 8.", "No decision waits for you."]);
    expect(summaryLines(en, view([]))).toEqual(["There is no active project yet."]);
  });

  it("names the late and the quiet projects", () => {
    const text = summaryLines(en, view([project("A", { overdue: 2 }), project("B", { quiet: true, quiet_for_days: 20 })], { conflicts: { too_early: [], same_day: [], count: 3, ahead_days: 60 } })).join(" ");
    expect(text).toContain("Overdue tasks: 2, in A.");
    expect(text).toContain("Projects without any record for 14 days or more: 1 (B).");
    expect(text).toContain("Date conflicts between projects: 3.");
  });
});

describe("the order of the projects", () => {
  it("swaps two neighbours in a new list and stops at the ends", () => {
    const order = ["a", "b", "c"];
    expect(moved(order, 1, -1)).toEqual(["b", "a", "c"]);
    expect(moved(order, 2, 1)).toEqual(order);
    expect(moved(order, 0, -1)).toEqual(order);
    expect(order).toEqual(["a", "b", "c"]);
  });

  it("marks a project as quiet only when the server counted it so", () => {
    const html = (row: ProjectProgress): string => renderToStaticMarkup(createElement(ProjectFacts, { project: row }));
    expect(html(project("A"))).not.toContain('data-testid="quiet"');
    expect(html(project("A", { quiet: true, quiet_for_days: 21 }))).toContain("21");
  });
});

describe("a search hit opens the item itself", () => {
  const open = (): SearchOpen => ({ onOpenGoal: vi.fn(), onOpenRun: vi.fn(), onOpenProject: vi.fn(), onOpenKnowledge: vi.fn(), onOpenMemory: vi.fn() });
  const hit = (change: Partial<SearchHit> = {}): SearchHit => ({ id: "i", project_id: "p", project_name: "P", project_archived: false, title: "T", status: "", ...change });

  it("goes to the document, the memory record, the task and the file", () => {
    const go = open();
    openHit("documents", hit(), go);
    openHit("memory", hit(), go);
    openHit("tasks", hit({ goal_id: "g" }), go);
    openHit("files", hit({ path: "docs/a.md" }), go);
    expect(go.onOpenKnowledge).toHaveBeenCalledWith("p", "i");
    expect(go.onOpenMemory).toHaveBeenCalledWith("p", "i");
    expect(go.onOpenGoal).toHaveBeenCalledWith("p", "g", "i");
    expect(go.onOpenProject).toHaveBeenCalledWith("p", "docs/a.md");
  });

  it("opens the project for an item of an archived one, which the work pages do not list", () => {
    const go = open();
    openHit("memory", hit({ project_archived: true }), go);
    expect(go.onOpenProject).toHaveBeenCalledWith("p");
    expect(go.onOpenMemory).not.toHaveBeenCalled();
  });
});
