// SPDX-License-Identifier: AGPL-3.0-only
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { PlanSteps } from "./goal-plan";
import { HttpError } from "./http";
import { hasMessage, LocaleContext, translator, type Locale } from "./i18n";
import { NAV_GROUPS, pageLabel } from "./navigation";
import { requestKey } from "./request-key";
import { SETTINGS_SECTIONS } from "./settings-sections";
import { goalClient, runAction } from "./work-api";
import type { LeftOut } from "./work-types";
import { codeText, refusalDetail, refusalText } from "./work-ui";

const t = translator("en");

describe("navigation", () => {
  it("has every page once and a label for each", () => {
    const ids = NAV_GROUPS.flatMap((group) => group.pages.map((item) => item.id));
    expect(new Set(ids).size).toBe(ids.length);
    for (const id of ids) expect(hasMessage(pageLabel(id))).toBe(true);
  });

  it("every settings section is shown in the page or is a page of the navigation", () => {
    const ids = new Set<string>(NAV_GROUPS.flatMap((group) => group.pages.map((item) => item.id)));
    for (const section of SETTINGS_SECTIONS) expect(section.page ? ids.has(section.page) : Boolean(section.render)).toBe(true);
  });
});

describe("refusals", () => {
  it("a plan without a step says the real reason and what to do, in both languages", () => {
    for (const code of ["PLAN_HAS_NO_STEPS", "LOCAL_MODEL_NOT_READY", "NO_LOCAL_MODEL_SEES_PICTURES", "WORK_KIND_NOT_AVAILABLE", "WAITS_FOR_ANOTHER_GOAL"]) {
      for (const locale of ["en", "zh-TW"] as const) expect(refusalText(translator(locale), code)).not.toContain(code);
    }
    expect(refusalText(t, "LOCAL_MODEL_NOT_READY")).toContain("Models shows the next step");
  });

  const refused = (detail: unknown): HttpError => new HttpError("SERVER_ERROR", 409, "TASK_DEPENDENCY_CYCLE", "r", false, "NO", detail);
  it("shows the server's detail after the code", () => {
    expect(refusalDetail(refused({ detail: "TASK_DEPENDENCY_CYCLE: A → B → A" }))).toBe("A → B → A");
    expect(refusalDetail(refused("TASK_DEPENDENCY_CYCLE: A → A"))).toBe("A → A");
    expect(refusalDetail(refused({ detail: "NOT_FOUND" }))).toBe("");
    expect(refusalDetail(new Error("x"))).toBe("");
  });
  it("shows an unknown code as it is", () => {
    expect(codeText(t, "cause", "BRAND_NEW")).toBe("BRAND_NEW");
    expect(refusalText(t, "PLAN_TOO_LARGE: 41/40")).toBe("The plan has too many steps: 41/40");
  });
});

describe("work calls", () => {
  it("only sends an action to a /control route", async () => {
    const f = vi.fn();
    await expect(runAction("token", { id: "x", method: "POST", path: "https://example.org/", authority: "SESSION" }, "k", f)).rejects.toThrow("ACTION_PATH_REFUSED");
    expect(f).not.toHaveBeenCalled();
  });

  it("guards each edit with what the person saw", async () => {
    vi.stubGlobal("location", { hostname: "127.0.0.1" });
    const f = vi.fn(async (_url: RequestInfo | URL, _init?: RequestInit) => new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } }));
    const client = goalClient("token", "p", "g", f);
    await client.moveTask("t", null, 2, 7);
    expect(String(f.mock.calls[0][0])).toContain("/control/projects/p/goals/g/tasks/t/move");
    expect(JSON.parse(String(f.mock.calls[0][1]?.body))).toEqual({ parent_id: null, position: 2, expected_revision: 7 });
    vi.unstubAllGlobals();
  });
});

describe("words of the work pages", () => {
  it("joins names in the way of the language", () => {
    expect([translator("en")("list.names", { names: ["A", "B"] }), translator("zh-TW")("list.names", { names: ["A", "B"] })]).toEqual(["A, B", "A、B"]);
    const waiting: LeftOut = { task_id: "c", title: "C", reason: "WAITS_FOR_A_TASK_LEFT_OUT", waiting_for: ["A", "B"] };
    const shown = (locale: Locale): string => renderToStaticMarkup(createElement(LocaleContext.Provider, { value: locale }, createElement(PlanSteps, { steps: [], leftOut: [waiting] })));
    expect(shown("en")).toContain("(A, B)");
    expect(shown("zh-TW")).toContain("(A、B)");
  });

  it("does not say that a task runs when only its run is open", () => {
    expect(translator("en")("task.state.RUNNING")).toBe("In a run");
    expect(translator("zh-TW")("task.state.RUNNING")).toBe("已納入執行");
  });
});

describe("request keys", () => {
  it("stay with the content until it was accepted", () => {
    const key = requestKey("web-task");
    const first = key.of({ title: "a" });
    expect(key.of({ title: "a" })).toBe(first);
    const edited = key.of({ title: "b" });
    expect(edited).not.toBe(first);
    key.settle();
    expect(key.of({ title: "b" })).not.toBe(edited);
  });
});
