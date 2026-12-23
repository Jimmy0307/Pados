// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { buildGoalTree, goalLinks, taskNodeId } from "./goal-map";
import { translator, type Locale } from "./i18n";
import { textOf } from "./map-canvas";
import { clampZoom, CULL_ABOVE, drawn, fitZoom, keyMove, ZOOM } from "./map-view";
import { allIds, layoutTree } from "./work-map";
import type { GoalMapData, MapTask } from "./work-types";

function mapTask(id: string, parent: string | null, change: Partial<MapTask> = {}): MapTask {
  return { id, parent_id: parent, title: `Task ${id}`, state: "READY", source: "DEPENDENCIES", waiting_for: [], waiting_outside: [], depends_on: [], work_kind: "CHECK_LINKS", revision: 1, run: null, ...change };
}

/** ``goals`` goals with ``size`` tasks each: every tenth task is a parent, each task waits for the one before it. */
function project(goals: number, size: number): GoalMapData {
  return { project_id: "p", closed_goals: 0, truncated: false, goals: Array.from({ length: goals }, (_, g) => ({ id: `g${g}`, objective: `Goal ${g}`, status: "ACTIVE", version: 1, links: [],
    tasks: Array.from({ length: size }, (_unused, n) => mapTask(`${g}-${n}`, n % 10 ? `${g}-${n - (n % 10)}` : null, n % 10 > 1 ? { depends_on: [`${g}-${n - 1}`] } : {})) })) };
}

const view = { left: 0, top: 0, width: 1300, height: 800 };

describe("a task that waits for another project", () => {
  it("names it, but not when its project has a higher classification", () => {
    const link = (id: string, title: string | null) => ({ id, relation: "DEPENDS_ON", direction: "OUT", own_goal_id: "g", own_task_id: "a", finished: false, gone: false, withheld: title === null, project_id: null,
      project_name: title && "Other", goal_id: null, task_id: null, title, due_date: null } as const);
    const tree = buildGoalTree({ id: "p", name: "P" }, { project_id: "p", closed_goals: 0, truncated: false, goals: [{ id: "g", objective: "Tidy", status: "ACTIVE", version: 1, links: [link("1", "Print"), link("2", null)],
      tasks: [mapTask("a", null, { state: "BLOCKED", waiting_outside: ["1", "2"] })] }] });
    expect(tree.children[0].children[0].blocking).toEqual({ key: "task.waitingFor", params: { names: ["Print (Other)", "•••"] } });
  });
});

describe("goal map", () => {
  const data: GoalMapData = { project_id: "p", closed_goals: 0, truncated: false, goals: [{ id: "g", objective: "Tidy", status: "ACTIVE", version: 1, links: [],
    tasks: [mapTask("a", null), mapTask("a1", "a"), mapTask("b", null, { state: "BLOCKED", waiting_for: ["a"], depends_on: ["a"] })] }] };
  const root = buildGoalTree({ id: "p", name: "Project" }, data);
  const layout = layoutTree(root, new Set(allIds(root)));

  it("shows goals, tasks and subtasks with the server's states", () => {
    const [goal] = root.children;
    expect(goal.children.map((node) => [node.id, node.kind, node.state])).toEqual([[taskNodeId("a"), "task", "waiting"], [taskNodeId("b"), "task", "blocked"]]);
    expect(goal.children[0].children[0].kind).toBe("subtask");
    expect(goal.children[1].blocking).toEqual({ key: "task.waitingFor", params: { names: ["Task a"] } });
    expect(["en", "zh-TW"].map((locale) => textOf(translator(locale as Locale), { key: "task.waitingFor", params: { names: ["A", "B"] } }))).toEqual(["Waits for: A, B", "等待：A、B"]);
    expect(goalLinks(data)).toEqual([{ from: taskNodeId("a"), to: taskNodeId("b") }]);
  });

  it("walks with the arrow keys", () => {
    expect(keyMove(layout, null, "ArrowDown")).toEqual({ select: "project:p" });
    expect(keyMove(layout, taskNodeId("a"), "ArrowRight")).toEqual({ select: taskNodeId("a1") });
    expect(keyMove(layout, taskNodeId("a"), "ArrowDown")).toEqual({ select: taskNodeId("b") });
    expect(keyMove(layout, taskNodeId("a1"), "ArrowLeft")).toEqual({ select: taskNodeId("a") });
    expect(keyMove(layoutTree(root, new Set(["project:p", "workgoal:g"])), taskNodeId("a"), "ArrowRight")).toEqual({ toggle: taskNodeId("a") });
    expect(keyMove(layout, taskNodeId("b"), "ArrowDown")).toBeNull();
    expect(keyMove(layout, taskNodeId("a"), "x")).toBeNull();
  });
});

describe("bounded drawing", () => {
  it("draws a small map whole", () => {
    const root = buildGoalTree({ id: "p", name: "P" }, project(2, 20));
    const layout = layoutTree(root, new Set(allIds(root)));
    const result = drawn(layout, goalLinks(project(2, 20)), view, 1, null);
    expect(result.bounded).toBe(false);
    expect(result.placed).toHaveLength(layout.placed.length);
  });

  it("draws only what is near the view of 5,000 tasks, at every zoom, and keeps the selected node", () => {
    const data = project(10, 500);
    const root = buildGoalTree({ id: "p", name: "P" }, data);
    const layout = layoutTree(root, new Set(allIds(root)));
    expect(layout.placed).toHaveLength(5011);
    const far = taskNodeId("9-499");
    for (const zoom of [ZOOM.min, 1, ZOOM.max]) {
      const result = drawn(layout, goalLinks(data), view, zoom, far);
      expect(result.bounded).toBe(true);
      expect(result.placed.length).toBeLessThan(CULL_ABOVE);
      expect(result.placed.some((item) => item.node.id === far)).toBe(true);
    }
  });

  it("limits the zoom and fits a map into the view", () => {
    expect([clampZoom(9), clampZoom(0.01), clampZoom(1.254)]).toEqual([ZOOM.max, ZOOM.min, 1.25]);
    expect(fitZoom({ width: 2000, height: 400 }, 1000, 800)).toBe(0.5);
    expect(fitZoom({ width: 100, height: 100 }, 1000, 800)).toBe(1);
  });
});
