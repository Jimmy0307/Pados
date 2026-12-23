# SPDX-License-Identifier: AGPL-3.0-only
"""The task tree rules: cycles through dependencies and hierarchy, waiting, and a stable work order."""
from __future__ import annotations

import time

from pados.work_management.graph import Node, TaskGraph, find_cycle, leaf_dependencies, waiting_for, work_order


def graph(tree: dict[str, str | None], edges: list[tuple[str, str]] | None = None) -> TaskGraph:
    return TaskGraph.build([Node(task, parent, index) for index, (task, parent) in enumerate(tree.items())], edges or [])


FLAT: dict[str, str | None] = {"a": None, "b": None, "c": None}
NESTED: dict[str, str | None] = {"p": None, "p1": "p", "p2": "p", "q": None}


def test_a_direct_and_a_long_cycle_are_found_and_a_diamond_is_not() -> None:
    assert find_cycle(graph(FLAT)) == []
    assert set(find_cycle(graph(FLAT, [("a", "b"), ("b", "a")]))) == {"a", "b"}
    assert set(find_cycle(graph(FLAT, [("a", "b"), ("b", "c"), ("c", "a")]))) == {"a", "b", "c"}
    diamond: dict[str, str | None] = {"a": None, "b": None, "c": None, "d": None}
    assert find_cycle(graph(diamond, [("d", "b"), ("d", "c"), ("b", "a"), ("c", "a")])) == []


def test_a_cycle_through_the_hierarchy_is_found() -> None:
    assert find_cycle(graph(NESTED, [("p1", "p")])) != []  # a child can not wait for its own parent to finish
    assert find_cycle(graph(NESTED, [("p", "p1")])) != []  # nor a parent start after its own child
    assert find_cycle(graph(NESTED, [("p1", "q"), ("q", "p")])) != []  # q waits for p, p1 waits for q
    assert find_cycle(graph(NESTED, [("p2", "p1"), ("q", "p")])) == []


def test_waiting_counts_the_dependencies_of_the_tasks_above() -> None:
    tree = graph(NESTED, [("p", "q"), ("p2", "p1")])
    assert waiting_for(tree, "p2", []) == ["p1", "q"]
    assert waiting_for(tree, "p2", ["q", "p1"]) == []


def test_a_dependency_on_a_parent_means_all_its_leaves() -> None:
    tree = graph(NESTED, [("q", "p")])
    assert leaf_dependencies(tree) == {"p1": [], "p2": [], "q": ["p1", "p2"]}
    assert work_order(tree) == ["p1", "p2", "q"]


def test_the_order_follows_dependencies_first_and_then_what_the_person_sees() -> None:
    assert work_order(graph(FLAT, [("a", "c")])) == ["b", "c", "a"]
    assert work_order(graph(NESTED)) == ["p1", "p2", "q"]


def test_an_edge_to_a_task_that_is_not_there_is_ignored() -> None:
    assert waiting_for(graph(FLAT, [("a", "archived")]), "a", []) == []


def test_a_large_chain_neither_overflows_nor_takes_long() -> None:
    size = 2000
    tree: dict[str, str | None] = {str(index): None for index in range(size)}
    chain = graph(tree, [(str(index), str(index - 1)) for index in range(1, size)])
    started = time.perf_counter()
    assert find_cycle(chain) == []
    assert work_order(chain) == [str(index) for index in range(size)]
    assert time.perf_counter() - started < 5
