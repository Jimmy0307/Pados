# SPDX-License-Identifier: AGPL-3.0-only
"""Pure rules of the task tree: what waits for what, whether that can ever finish, and in which order to work.

A task has a start and an end. A child starts after its parent starts and a parent ends after its children end, so a
dependency on a parent waits for all its children, and a dependency of a parent holds back all its children. A cycle
over starts and ends is work that can never finish; this also catches cycles that pass through the hierarchy.
"""
from __future__ import annotations

import heapq
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

Event = tuple[str, str]  # (task id, "start" | "end")


@dataclass(frozen=True)
class Node:
    id: str
    parent_id: str | None
    position: int


@dataclass(frozen=True)
class TaskGraph:
    nodes: Mapping[str, Node]
    depends_on: Mapping[str, tuple[str, ...]]
    # Unfinished work of other goals that a task waits for, by the id of the link (``links``).
    outside: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def build(cls, nodes: Iterable[Node], edges: Iterable[tuple[str, str]],
              outside: Mapping[str, tuple[str, ...]] | None = None) -> TaskGraph:
        by_id = {node.id: node for node in nodes}
        depends: dict[str, tuple[str, ...]] = {}
        for task, needed in edges:
            if task in by_id and needed in by_id:
                depends[task] = (*depends.get(task, ()), needed)
        return cls(nodes=by_id, depends_on=depends, outside=dict(outside or {}))

    def children(self) -> dict[str | None, list[str]]:
        result: dict[str | None, list[str]] = {}
        for node in sorted(self.nodes.values(), key=lambda item: (item.position, item.id)):
            result.setdefault(node.parent_id, []).append(node.id)
        return result

    def ancestors(self, task_id: str) -> list[str]:
        """Nearest first; stops at a repeated id, so a damaged tree can not loop."""
        found: list[str] = []
        parent = self.nodes[task_id].parent_id
        while parent is not None and parent in self.nodes and parent not in found:
            found.append(parent)
            parent = self.nodes[parent].parent_id
        return found

    def tree_order(self) -> list[str]:
        """Depth first, siblings by position: the order a person sees."""
        children = self.children()
        stack = list(reversed(children.get(None, [])))
        ordered: list[str] = []
        while stack:
            current = stack.pop()
            ordered.append(current)
            stack.extend(reversed(children.get(current, [])))
        return ordered

    def leaves(self) -> list[str]:
        parents = {node.parent_id for node in self.nodes.values()}
        return [task for task in self.tree_order() if task not in parents]


def _after(graph: TaskGraph) -> dict[Event, list[Event]]:
    """For each event, the events that must come before it."""
    before: dict[Event, list[Event]] = {}
    for node in graph.nodes.values():
        before.setdefault((node.id, "start"), [])
        before.setdefault((node.id, "end"), []).append((node.id, "start"))
        if node.parent_id in graph.nodes:
            before[(node.id, "start")].append((str(node.parent_id), "start"))
            before.setdefault((str(node.parent_id), "end"), []).append((node.id, "end"))
    for task, needed in graph.depends_on.items():
        before[(task, "start")].extend((item, "end") for item in needed)
    return before


def find_cycle(graph: TaskGraph) -> list[str]:
    """The task ids of one cycle in waiting order, or an empty list."""
    before = _after(graph)
    done: set[Event] = set()
    for root in before:
        path: list[Event] = []
        on_path: set[Event] = set()
        stack: list[tuple[Event, bool]] = [(root, False)]
        while stack:
            event, leaving = stack.pop()
            if leaving:
                path.pop()
                on_path.discard(event)
                done.add(event)
                continue
            if event in on_path:
                loop = path[path.index(event):]
                return list(dict.fromkeys(task for task, _ in loop))
            if event in done:
                continue
            path.append(event)
            on_path.add(event)
            stack.append((event, True))
            stack.extend((item, False) for item in before[event])
    return []


def waiting_for(graph: TaskGraph, task_id: str, done: Iterable[str]) -> list[str]:
    """The unfinished tasks this one waits for, its own dependencies and those of the tasks above it."""
    finished = set(done)
    needed = [item for owner in (task_id, *graph.ancestors(task_id)) for item in graph.depends_on.get(owner, ())]
    return [item for item in dict.fromkeys(needed) if item not in finished]


def waiting_outside(graph: TaskGraph, task_id: str) -> list[str]:
    """The links to unfinished work of other goals that hold this task back, its own and those of the tasks above it."""
    return list(dict.fromkeys(link for owner in (task_id, *graph.ancestors(task_id))
                              for link in graph.outside.get(owner, ())))


def leaf_dependencies(graph: TaskGraph) -> dict[str, list[str]]:
    """For each leaf, every leaf that must be finished first (a dependency on a parent means all its leaves)."""
    leaves = graph.leaves()
    under: dict[str, list[str]] = {}
    for leaf in leaves:
        for owner in (leaf, *graph.ancestors(leaf)):
            under.setdefault(owner, []).append(leaf)
    return {leaf: list(dict.fromkeys(item for needed in waiting_for(graph, leaf, ()) for item in under.get(needed, [])))
            for leaf in leaves}


def work_order(graph: TaskGraph) -> list[str]:
    """Leaves in dependency order; among the ones that are free, the order a person sees."""
    needs = leaf_dependencies(graph)
    rank = {leaf: index for index, leaf in enumerate(needs)}
    missing = {leaf: len(items) for leaf, items in needs.items()}
    unlocks: dict[str, list[str]] = {}
    for leaf, items in needs.items():
        for item in items:
            unlocks.setdefault(item, []).append(leaf)
    free = [(rank[leaf], leaf) for leaf, count in missing.items() if count == 0]
    heapq.heapify(free)
    ordered: list[str] = []
    while free:
        _, leaf = heapq.heappop(free)
        ordered.append(leaf)
        for follower in unlocks.get(leaf, []):
            missing[follower] -= 1
            if missing[follower] == 0:
                heapq.heappush(free, (rank[follower], follower))
    return ordered
