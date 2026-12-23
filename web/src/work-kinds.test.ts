// SPDX-License-Identifier: AGPL-3.0-only
// The form of a kind of work comes from the server's schema alone, and sends only what the server takes.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AchieveForm, GoalNumbers, openWork } from "./goal-achieve";
import { LocaleContext, type Locale } from "./i18n";
import { KindFields, KindSelect } from "./kind-form";
import { loopOutputs, readOutput } from "./run-outputs";
import { emptyInputs, inputsReady, sentInputs, type KindField, type WorkKindView } from "./work-kinds";
import type { Goal } from "./work-types";

const label = (en: string) => ({ zh: `${en}（中）`, en });
const field = (name: string, kind: KindField["kind"], more: Partial<KindField> = {}): KindField =>
  ({ name, kind, label: label(name), maximum: 5, help: null, required: true, formats: [], choices: [], columns: [], ...more });
const column = (name: string, required: boolean, values: string[] = []) => ({ name, label: label(name), required, maximum: 50, choices: values.map((value) => ({ value, label: label(value) })) });
const kind = (id: string, inputs: KindField[], refusal: string | null = null): WorkKindView =>
  ({ id, version: "1", label: label(id), help: label(`${id} help`), runs: "TOOL", acceptable: true, inputs, outputs: [], refusal });
const report = kind("NEW_KIND", [field("facts", "TABLE", { columns: [column("section", true, ["D1", "D2"]), column("fact", true), column("source", false)] }),
  field("documents", "DOCUMENTS", { required: false }), field("language", "CHOICE", { choices: [{ value: "zh", label: label("Chinese") }] })]);
const show = (element: ReactElement, locale: Locale = "en"): string => renderToStaticMarkup(createElement(LocaleContext.Provider, { value: locale }, element));

afterEach(() => vi.unstubAllGlobals());

describe("typed inputs", () => {
  it("start with the first choice and one row, which alone is not ready", () => {
    const values = emptyInputs(report);
    expect(values).toEqual({ facts: [{ section: "D1", fact: "", source: "" }], documents: [], language: "zh" });
    expect(inputsReady(report, values)).toBe(false);
    expect(inputsReady(undefined, {})).toBe(false);
    expect(inputsReady(kind("CHECK_LINKS", []), {})).toBe(true);
  });

  it("send no title, no empty row and no empty field", () => {
    const values = { facts: [{ section: "D1", fact: " Ann leads ", source: "" }, { section: "D2", fact: "", source: "" }], documents: [], language: "zh" };
    expect(sentInputs(report, values)).toEqual({ facts: [{ section: "D1", fact: "Ann leads" }], language: "zh" });
    expect(inputsReady(report, values)).toBe(true);
    expect(sentInputs(report, { ...values, documents: [{ document_id: "a", version: 2, title: "Plan" }] }).documents).toEqual([{ document_id: "a", version: 2 }]);
  });

  it("keep a row that lacks a required cell from being sent", () => {
    expect(inputsReady(report, { facts: [{ section: "D1", fact: "", source: "minutes" }], documents: [], language: "zh" })).toBe(false);
  });
});

describe("the form", () => {
  it("draws a kind it has never heard of, in the page's language", () => {
    const fields = createElement(KindFields, { auth: "t", projectId: "", kind: report, values: emptyInputs(report), onValues: () => undefined });
    for (const name of ["facts-0-section", "facts-0-fact", "facts-0-source", "input-language"]) expect(show(fields)).toContain(`name="${name}"`);
    expect(show(fields, "zh-TW")).toContain("facts（中）");
  });

  it("offers the summary only when the server reports a usable local model, and says why not", () => {
    const list = (refusal: string | null) => show(createElement(KindSelect, { kinds: [kind("CHECK_LINKS", []), kind("SUMMARIZE", [], refusal)], value: "CHECK_LINKS", onChange: () => undefined, name: "work-kind", label: "Kind" }));
    expect(list(null)).not.toContain("disabled");
    expect(list("LOCAL_MODEL_NOT_READY")).toContain('<option value="SUMMARIZE" disabled="">');
    expect(list("LOCAL_MODEL_NOT_READY")).toContain("no usable local AI model");
  });
});

describe("files of a run", () => {
  it("lists each job's files once and reads one with the browser's own session", async () => {
    vi.stubGlobal("location", { hostname: "127.0.0.1" });
    const asked: string[] = [];
    const f = (async (url: string) => {
      asked.push(url);
      if (url.endsWith("/iterations")) return Response.json({ iterations: [{ job_id: "j1" }, { job_id: "j1" }, { job_id: null }] });
      if (url.endsWith("/outputs")) return Response.json({ outputs: [{ name: "table.csv", sha256: "a" }] });
      return url.includes("gone") ? Response.json({ detail: "OUTPUT_NOT_FOUND" }, { status: 404 }) : new Response("a,b");
    }) as unknown as typeof fetch;
    const files = await loopOutputs("token", "l1", f);
    expect(files).toEqual([{ job_id: "j1", name: "table.csv", sha256: "a" }]);
    expect(await (await readOutput("token", files[0], f)).text()).toBe("a,b");
    expect(asked).toEqual(["/control/loops/l1/iterations", "/control/jobs/j1/outputs", "/control/jobs/j1/outputs/table.csv"]);
    await expect(readOutput("token", { ...files[0], name: "gone" }, f)).rejects.toMatchObject({ code: "OUTPUT_NOT_FOUND", status: 404 });
  });
});

describe("closing a goal", () => {
  const progress = { tasks: 3, tasks_done: 2, tasks_failed: 0, results_accepted: 1, results_waiting: 0, runs_open: 0 };
  it("shows the numbers and asks to confirm open work before the button works", () => {
    expect(show(createElement(GoalNumbers, { progress }))).toContain("2 of 3 tasks done");
    const goal = { success_criteria: ["All links work"] } as unknown as Goal;
    const form = (open: typeof progress) => show(createElement(AchieveForm, { goal, progress: open, busy: false, onAchieve: async () => true, onCancel: () => undefined }));
    expect(openWork(progress)).toBe(true);
    expect(form(progress)).toContain('name="open-work-seen"');
    expect(form(progress)).toMatch(/type="submit" disabled=""/);
    const done = { ...progress, tasks_done: 3 };
    expect(form(done)).not.toContain("open-work-seen");
    expect(form(done)).not.toMatch(/type="submit" disabled=""/);
    expect(form(done)).toContain("All links work");
    expect(openWork({ ...done, results_waiting: 1 })).toBe(true);
  });
});
