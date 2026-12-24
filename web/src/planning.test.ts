// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it, vi } from "vitest";
import { hasMessage, translator } from "./i18n";
import { arrowsOf, barOf, columnsOf, dayNumber, dayOf, isOverdue, linkName, localDay, readPlanFile, scaleOf, ticksOf, timelineRows } from "./planning";
import type { Card, ItemLink, PlanningGoal, PlanningPage, SearchHit } from "./planning-types";
import { openHit, type SearchOpen } from "./search-page";
import { conflictText } from "./timeline-page";
import { reasonText } from "./today-page";

const card = (id: string, change: Partial<Card> = {}): Card => ({ id, goal_id: "g", parent_id: null, title: id.toUpperCase(), state: "READY", source: "DEPENDENCIES", waiting_for: [], waiting_outside: [], depends_on: [],
  work_kind: null, revision: 1, subtasks: 0, subtasks_done: 0, start_date: null, due_date: null, priority: "NORMAL", milestone_id: null, owner_label: "", moves: {}, ...change });
const goal = (tasks: Card[], change: Partial<PlanningGoal> = {}): PlanningGoal => ({ id: "g", objective: "Goal", status: "ACTIVE", start_date: null, due_date: null, revision: 0, progress: { done: 0, total: tasks.length }, tasks, ...change });
const link = (change: Partial<ItemLink> = {}): ItemLink => ({ id: "l", relation: "DEPENDS_ON", direction: "OUT", own_goal_id: "g", own_task_id: "a", finished: false, gone: false, withheld: false, project_id: "p2", project_name: "Other",
  goal_id: "g2", task_id: "x", title: "Print", due_date: null, ...change });
const page = (goals: PlanningGoal[], change: Partial<PlanningPage> = {}): PlanningPage => ({ project: { id: "p", name: "P" }, states: ["READY", "BLOCKED", "RUNNING", "FAILED", "DONE"], goals, milestones: [], links: [], conflicts: [], closed_goals: 0, truncated: false, ...change });

describe("days", () => {
  it("takes the day of the person and counts days without a time zone", () => {
    expect(localDay(new Date(2026, 0, 5, 0, 30))).toBe("2026-01-05");
    expect(dayOf(dayNumber("2026-02-28") + 1)).toBe("2026-03-01");
  });
  it("is overdue after the due day only, and never when done", () => {
    expect([isOverdue("2026-12-23", "READY", "2026-12-24"), isOverdue("2026-12-24", "READY", "2026-12-24"), isOverdue("2026-12-23", "DONE", "2026-12-24"), isOverdue(null, "READY", "2026-12-24")]).toEqual([true, false, false, false]);
  });
});

describe("the board", () => {
  it("puts each card in the column of its state, the earliest due first", () => {
    const columns = columnsOf(page([goal([card("a"), card("b", { due_date: "2026-12-30" }), card("c", { state: "DONE" })]), goal([card("d", { due_date: "2026-12-29", goal_id: "h" })], { id: "h" })]), null);
    expect(columns.map((column) => column.cards.map((item) => item.id))).toEqual([["d", "b", "a"], [], [], [], ["c"]]);
    expect(columnsOf(page([goal([card("a")]), goal([card("d")], { id: "h" })]), "h")[0].cards.map((item) => item.id)).toEqual(["d"]);
  });
});

describe("the timeline", () => {
  const found = page([goal([card("a", { start_date: "2026-12-20", due_date: "2026-12-22" }), card("b", { due_date: "2026-12-26", depends_on: ["a"] }), card("c", { parent_id: "b" })])],
    { milestones: [{ id: "m", title: "Beta", due_date: "2026-12-31", revision: 1, archived_at: null }, { id: "old", title: "Old", due_date: "2026-01-01", revision: 2, archived_at: "2026-02-01" }], links: [link({ withheld: true, title: null, project_name: null })] });
  const { dated, undated } = timelineRows(found, "2026-12-24");
  it("separates items without a date and leaves archived milestones out", () => {
    expect([dated.map((row) => row.id), undated.map((row) => row.id)]).toEqual([["m", "a", "b"], ["g", "c"]]);
    expect(undated[1].depth).toBe(2);
    expect(dated[1]).toMatchObject({ overdue: true, waitsFor: ["•••"] });
    expect(dated[2].waitsFor).toEqual(["A"]);
  });
  it("covers all dates and today, and places bars and arrows", () => {
    const scale = scaleOf(dated, "2026-12-24");
    expect(dayOf(scale.first)).toBe("2026-12-17");
    expect(barOf(dated[1], scale)).toEqual({ from: 3, to: 5 });
    expect(barOf(dated[2], scale)).toEqual({ from: 9, to: 9 });
    expect(arrowsOf(found, dated)).toEqual([{ from: 1, to: 2 }]);
    expect(ticksOf(scale).map((tick) => tick.label)).toEqual(["12-21", "12-28"]);
    expect(ticksOf({ first: dayNumber("2026-01-15"), days: 90 }).map((tick) => tick.label)).toEqual(["2026-02", "2026-03", "2026-04"]);
  });
});

describe("names and words", () => {
  it("never makes up a name for a withheld item", () => {
    expect(linkName(link({ withheld: true, title: null, project_name: null }))).toBe("•••");
    expect(linkName(link())).toBe("Print (Other)");
    expect(conflictText(translator("en"), { code: "DUE_BEFORE_PREREQUISITE", goal_id: "g", task_id: "a", other: null })).toContain("an item that is not named here");
  });
  it("fills the reasons of the suggested order", () => {
    expect(reasonText(translator("zh-TW"), { code: "OVERDUE", days: 3 })).toBe("逾期 3 天");
    expect(reasonText(translator("en"), { code: "UNLOCKS", count: 2 })).toBe("unblocks 2");
    expect(reasonText(translator("en"), { code: "NEW_RULE" })).toBe("NEW_RULE");
  });
  it("has words for every reason a card can not move", () => {
    const codes = ["MOVE_COUNTED_FROM_SUBTASKS", "MOVE_RUNNING_NEEDS_AN_APPROVED_PLAN", "MOVE_PADOS_DOES_NOT_RUN_THIS", "MOVE_FAILED_COMES_FROM_A_RUN", "MOVE_BLOCKED_COMES_FROM_DEPENDENCIES", "MOVE_DONE_COMES_FROM_A_RUN", "MOVE_WAITS_FOR_OTHER_WORK", "MOVE_STATE_COMES_FROM_A_RUN"];
    expect(codes.filter((code) => !hasMessage(`board.reason.${code}`))).toEqual([]);
  });
});

describe("files and hits", () => {
  it("reads only a JSON object, also with a byte order mark", () => {
    expect([readPlanFile("\ufeff{\"a\":1}"), readPlanFile("[1]"), readPlanFile("no")]).toEqual([{ a: 1 }, null, null]);
  });
  it("opens each hit where it is shown, and the project when that is archived", () => {
    const open = { onOpenGoal: vi.fn<SearchOpen["onOpenGoal"]>(), onOpenRun: vi.fn<SearchOpen["onOpenRun"]>(), onOpenProject: vi.fn<SearchOpen["onOpenProject"]>(), onOpenKnowledge: vi.fn<SearchOpen["onOpenKnowledge"]>(), onOpenMemory: vi.fn<SearchOpen["onOpenMemory"]>() };
    const hit = (change: Partial<SearchHit> = {}): SearchHit => ({ id: "i", project_id: "p", project_name: "P", project_archived: false, title: "x", status: "", ...change });
    openHit("tasks", hit({ goal_id: "g" }), open);
    openHit("goals", hit({ id: "g", goal_id: "g", project_archived: true }), open);
    openHit("results", hit({ loop_id: "l" }), open);
    openHit("documents", hit(), open);
    openHit("memory", hit(), open);
    expect(open.onOpenGoal.mock.calls).toEqual([["p", "g", "i"]]);
    expect(open.onOpenProject.mock.calls).toEqual([["p"]]);
    expect([open.onOpenRun.mock.calls, open.onOpenKnowledge.mock.calls, open.onOpenMemory.mock.calls]).toEqual([[["p", "l"]], [["p", "i"]], [["p", "i"]]]);
  });
});
