// SPDX-License-Identifier: AGPL-3.0-only
// The open goals and their tasks as a tree for 工作心智圖. The states come from the server; nothing is worked out here.
import type { MapNode, NodeState } from "./work-map";
import type { Link } from "./map-view";
import { linkName } from "./planning";
import type { GoalMapData, MapTask, TaskState } from "./work-types";

const STATES: Readonly<Record<TaskState, NodeState>> = { DONE: "done", RUNNING: "active", READY: "waiting", BLOCKED: "blocked", FAILED: "failed" };
export const goalNodeId = (id: string): string => `workgoal:${id}`;
export const taskNodeId = (id: string): string => `worktask:${id}`;

type Base = Pick<MapNode, "blocking" | "next" | "history" | "facts">;
const EMPTY: Base = { blocking: null, next: null, history: [], facts: [] };

function taskNode(task: MapTask, projectId: string, goalId: string, titles: ReadonlyMap<string, string>, children: ReadonlyMap<string, MapTask[]>, outside: ReadonlyMap<string, string>): MapNode {
  const names = (ids: readonly string[]): string[] => ids.map((id) => titles.get(id) ?? id);
  const waits = [...names(task.waiting_for), ...task.waiting_outside.map((id) => outside.get(id) ?? id)];
  return {
    ...EMPTY, id: taskNodeId(task.id), kind: task.parent_id ? "subtask" : "task", title: { text: task.title }, status: task.state, statusText: { key: `task.state.${task.state}` },
    state: STATES[task.state], blocking: waits.length ? { key: "task.waitingFor", params: { names: waits } } : null,
    next: { key: `task.source.${task.source}` }, dependencies: names(task.depends_on).map((text) => ({ text })), search: `${task.title} ${task.state}`.toLowerCase(),
    refs: { projectId, goalId, taskId: task.id, loopId: task.run?.loop_id }, children: (children.get(task.id) ?? []).map((child) => taskNode(child, projectId, goalId, titles, children, outside)),
  };
}

export function buildGoalTree(project: { id: string; name: string }, data: GoalMapData): MapNode {
  const goals = data.goals.map((goal): MapNode => {
    const titles = new Map(goal.tasks.map((task) => [task.id, task.title]));
    const outside = new Map(goal.links.map((link) => [link.id, linkName(link)]));
    const children = new Map<string, MapTask[]>();
    for (const task of goal.tasks) if (task.parent_id) children.set(task.parent_id, [...(children.get(task.parent_id) ?? []), task]);
    return { ...EMPTY, id: goalNodeId(goal.id), kind: "goal", title: { text: goal.objective }, status: goal.status, state: goal.status === "DRAFT" ? "waiting" : "active", dependencies: [],
      search: `${goal.objective} ${goal.status}`.toLowerCase(), refs: { projectId: project.id, goalId: goal.id },
      children: goal.tasks.filter((task) => !task.parent_id).map((task) => taskNode(task, project.id, goal.id, titles, children, outside)) };
  });
  return { ...EMPTY, id: `project:${project.id}`, kind: "project", title: { text: project.name }, status: "ACTIVE", state: "active", dependencies: [], search: project.name.toLowerCase(),
    refs: { projectId: project.id }, children: goals };
}

export function goalLinks(data: GoalMapData): Link[] {
  return data.goals.flatMap((goal) => goal.tasks.flatMap((task) => task.depends_on.map((needed) => ({ from: taskNodeId(needed), to: taskNodeId(task.id) }))));
}
