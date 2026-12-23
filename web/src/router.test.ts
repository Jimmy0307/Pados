// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { wrapFocus } from "./dialog";
import { englishKeys } from "./i18n";
import { ALL_PAGES, CONTROL_PAGES, groupOf, HOME_PAGE, NAV_GROUPS, pageLabel } from "./navigation";
import { leavesView, parseRoute, routeHash } from "./router";

const PROJECT = "11111111-1111-4111-8111-111111111111";

describe("page addresses", () => {
  it("name a page and what is open in it, and read back the same", () => {
    const route = { page: "goals", project: PROJECT, goal: "g-1", task: "t-1" } as const;
    expect(routeHash(route)).toBe(`#/goals?project=${PROJECT}&goal=g-1&task=t-1`);
    expect(parseRoute(routeHash(route))).toEqual(route);
    for (const page of ALL_PAGES) expect(parseRoute(routeHash({ page }))).toEqual({ page });
  });

  it("read a document name with spaces and Chinese letters", () => {
    const route = { page: "knowledge", document: "文件 v2/README.md" } as const;
    expect(parseRoute(routeHash(route))).toEqual(route);
  });

  it("drop what they do not know: other pages, other parameters, markup and long values", () => {
    for (const hash of ["", "#", "#main", "#/nowhere", "#/constructor", "#/goals/extra", "/goals"]) expect(parseRoute(hash)).toBeNull();
    expect(parseRoute("#/goals?project=%3Cscript%3E&next=https%3A%2F%2Fexample.com&goal=g1")).toEqual({ page: "goals", goal: "g1" });
    expect(parseRoute(`#/goals?goal=${"a".repeat(201)}`)).toEqual({ page: "goals" });
  });

  it("selecting a task stays in the view; another goal or page leaves it", () => {
    const goal = { page: "goals", project: PROJECT, goal: "g" } as const;
    expect(leavesView(goal, { ...goal, task: "t" })).toBe(false);
    expect(leavesView(goal, { ...goal, goal: "h" })).toBe(true);
    expect(leavesView(goal, { page: "monitor" })).toBe(true);
  });
});

describe("the navigation", () => {
  const listed = NAV_GROUPS.flatMap((group) => group.pages.map((item) => item.id));

  it("reaches every page exactly once, each with a message as its name", () => {
    expect([...listed].sort()).toEqual([...ALL_PAGES].sort());
    for (const page of ALL_PAGES) expect(englishKeys()).toContain(pageLabel(page));
  });

  it("opens on a page of an unfolded group that a person works in", () => {
    const group = NAV_GROUPS.find((item) => item.id === groupOf(HOME_PAGE));
    expect(group?.folded).toBeFalsy();
    expect(HOME_PAGE).not.toBe("corpus");
    expect(CONTROL_PAGES.has(HOME_PAGE)).toBe(true);
  });
});

describe("focus inside a dialog", () => {
  it("wraps at both ends and leaves the steps in between to the browser", () => {
    const items = ["a", "b", "c"];
    expect(wrapFocus(items, "c", false)).toBe("a");
    expect(wrapFocus(items, "a", true)).toBe("c");
    expect(wrapFocus(items, "b", false)).toBeNull();
    expect(wrapFocus(items, null, false)).toBe("a");
    expect(wrapFocus([], null, false)).toBeNull();
  });
});
