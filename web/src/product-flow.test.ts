// SPDX-License-Identifier: AGPL-3.0-only
// The product work loop's pure logic: the deterministic plan, the captured root goal, the probe's evidence, the run
// phase, the decision state (never "accepted" without a recorded APPROVE), and plain-language failures.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { HttpError } from "./http";
import { DEFAULT_LOCALE, englishKeys, missingTranslations, translate } from "./i18n";
import { RequestKeys,
  canMakePlan, candidateState, failureView, isStopped, loopPhase, markdownBlocks,
  isDraftRun, isKindRun, isModelAnswer, parseDraft, parseProbeReport, rootGoalId,
} from "./product-flow";
import { MarkdownPreview } from "./product-ui";

describe("i18n", () => {
  it("defaults to Traditional Chinese, with every key in both languages", () => {
    expect(DEFAULT_LOCALE).toBe("zh-TW");
    expect(translate("zh-TW", "work.submit")).toBe("提交候選結果");
    expect(translate("en", "work.submit")).toBe("Submit result candidate");
    expect(translate("zh-TW", "lang.switch")).toBe("中文 / English");
    expect(translate("zh-TW", "projects.created", { name: "示範" })).toBe("已建立專案 示範。");
    expect(translate("en", "work.run.progress", { current: 1 })).toBe("Iteration 1 of at most {max}");
  });

  it("never sends a person who is paired to a field that only an unpaired page shows", () => {
    for (const key of ["providers.operatorOnly", "models.operatorOnly", "measure.operatorOnly", "spending.operatorOnly", "usage.price.operatorOnly"] as const) {
      expect(translate("zh-TW", key)).not.toMatch(/上方/);
      expect(translate("en", key)).not.toMatch(/\babove\b/);
      expect(translate("zh-TW", key)).toMatch(/登出/);
      expect(translate("en", key)).toMatch(/log out/i);
    }
    for (const key of ["providers.operatorOnly", "models.operatorOnly", "measure.operatorOnly"] as const) {
      expect(translate("zh-TW", key)).toContain("「設定 AI」");
      expect(translate("en", key)).toContain("Set up AI");
    }
  });

  it("translates every message", () => {
    expect(missingTranslations("zh-TW")).toEqual([]);
    expect(englishKeys().length).toBeGreaterThan(100);
    // The web boundary lint's forbidden words, built from fragments so this test itself stays lint-clean.
    const forbidden = new RegExp(["sec" + "ret", "pass" + "word", "creden" + "tial"].join("|"), "i");
    for (const key of englishKeys()) {
      expect(translate("zh-TW", key)).not.toMatch(forbidden);
      expect(translate("en", key)).not.toMatch(forbidden);
    }
  });

  it("labels the template plan as deterministic and AI-free in both languages", () => {
    expect(translate("zh-TW", "work.plan.source")).toContain("未使用 AI");
    expect(translate("en", "work.plan.source")).toBe("Deterministic template, no AI");
  });
});

describe("run kinds", () => {
  it("knows a run of registered kinds, and keeps the link check's own words", () => {
    const plans = [{ id: "a", steps: [{ required_capability: "RUN_STATIC_ANALYSIS", command_id: "kind_eight_d_report" }] },
      { id: "b", steps: [{ required_capability: "RUN_STATIC_ANALYSIS", command_id: "markdown_reference_check" }, { required_capability: "RUN_STATIC_ANALYSIS", command_id: "kind_eight_d_report" }] }];
    expect(["a", "b", "c", undefined].map((plan) => isKindRun(plans, plan))).toEqual([true, false, false, false]);
  });

  it("knows a run that only drafted text", () => {
    const plans = [{ id: "a", steps: [{ required_capability: "SUMMARIZE" }] }, { id: "b", steps: [{ required_capability: "RUN_STATIC_ANALYSIS" }] },
      { id: "c", steps: [] }];
    expect(["a", "b", "c", "d", undefined].map((plan) => isDraftRun(plans, plan))).toEqual([true, false, false, false, false]);
  });

  it("reads the model's draft and nothing from the link check's output", () => {
    expect(parseDraft(JSON.stringify({ result_summary: " 草稿 " }))).toBe("草稿");
    expect(parseDraft(JSON.stringify({ result_summary: JSON.stringify({ result_summary: "內層" }) }))).toBe("內層");
    for (const text of [JSON.stringify({ outcome: "COMPLETE" }), "", null, "not json", "[]", "null"]) expect(parseDraft(text)).toBeNull();
  });

  it("recognizes a model's answer also when it is cut off, so a failed run never shows it unlabelled", () => {
    const answer = JSON.stringify({ result_summary: "not JSON although a schema was asked for" }, null, 2);
    for (const text of [answer, answer.slice(0, 40)]) expect(isModelAnswer(text)).toBe(true);
    for (const text of ['{"outcome": "COMPLETE"}', "3 files checked", "", null]) expect(isModelAnswer(text)).toBe(false);
  });

  it("reads the captured envelope's root goal and nothing else", () => {
    const body = JSON.stringify({ request_text: "x", task_envelope: { normalized_goals: [{ goal_id: "goal-root:1" }] } });
    expect(rootGoalId(body)).toBe("goal-root:1");
    expect(rootGoalId("plain text")).toBeNull();
    expect(rootGoalId(JSON.stringify({ task_envelope: {} }))).toBeNull();
    expect(rootGoalId(undefined)).toBeNull();
  });
});

describe("evidence and states", () => {
  it("parses the probe report and its broken links", () => {
    const report = parseProbeReport(JSON.stringify({ files_checked: 2, references_checked: 2, broken: [{ file: "guide.md", target: "missing.md" }, { bad: 1 }] }));
    expect(report).toEqual({ filesChecked: 2, referencesChecked: 2, broken: [{ file: "guide.md", target: "missing.md" }], error: null });
    expect(parseProbeReport("not json")?.error).toBe("REPORT_UNREADABLE");
    expect(parseProbeReport("")).toBeNull();
  });

  it("maps loop statuses to phases and stops stepping when the loop waits", () => {
    expect(loopPhase("RUNNING")).toBe("running");
    expect(loopPhase("WAITING_HUMAN")).toBe("waiting_human");
    expect(loopPhase("FAILED_TERMINAL")).toBe("failed");
    expect(loopPhase("COMPLETED")).toBe("completed");
    expect(isStopped("RUNNING")).toBe(false);
    expect(isStopped("READY")).toBe(false);
    for (const status of ["COMPLETED", "WAITING_HUMAN", "PAUSED", "BLOCKED", "CANCELLED", "TIMED_OUT"]) expect(isStopped(status)).toBe(true);
  });

  it("never reports acceptance without a recorded APPROVE decision", () => {
    expect(candidateState(null)).toBeNull();
    expect(candidateState({ verification_status: "PASSED", approval_status: "PENDING", decision: null })).toBe("WAITING_STEP_UP");
    expect(candidateState({ verification_status: "PASSED", approval_status: "APPROVED", decision: null })).toBe("WAITING_STEP_UP");
    expect(candidateState({ verification_status: "PASSED", decision: "APPROVE" })).toBe("ACCEPTED");
    expect(candidateState({ verification_status: "PASSED", decision: "REJECT" })).toBe("REJECTED");
    expect(candidateState({ verification_status: "FAILED", decision: "APPROVE" })).toBe("VERIFICATION_FAILED");
  });

  it("turns refusals into plain words and keeps the technical code", () => {
    const stepUp = new HttpError("SERVER_ERROR", 403, "RESULT_ACCEPTANCE_REQUIRES_STEP_UP", "req-1", false, "NO");
    expect(failureView(stepUp)).toEqual({ key: "error.RESULT_ACCEPTANCE_REQUIRES_STEP_UP", code: "RESULT_ACCEPTANCE_REQUIRES_STEP_UP", requestId: "req-1", status: 403 });
    const transition = new HttpError("SERVER_ERROR", 409, "LOOP_TRANSITION_REFUSED: the loop is unknown", "r", false, "NO");
    expect(failureView(transition).key).toBe("error.LOOP_TRANSITION_REFUSED");
    expect(failureView(new HttpError("SESSION_STALE", 403, "CSRF_INVALID", "r", false, "NO")).key).toBe("error.SESSION");
    expect(failureView(new HttpError("WRITE_OUTCOME_UNKNOWN", 0, "WRITE_OUTCOME_UNKNOWN", "r", false, "UNKNOWN")).key).toBe("error.WRITE_OUTCOME_UNKNOWN");
    expect(failureView(new HttpError("SERVER_ERROR", 500, "SOMETHING_NEW", "r", false, "NO")).key).toBe("error.generic");
    expect(failureView(new Error("boom")).code).toBe("boom");
  });
});

describe("markdown preview", () => {
  it("reads headings, items, code and links as text", () => {
    const blocks = markdownBlocks("# 使用指南\r\n\n請閱讀[說明](README.md) 與 [網站](https://example.com)。\n- [壞](missing.md)\n```\n[not](a link)\n```\n<script>x</script>");
    expect(blocks[0]).toEqual({ kind: "heading", level: 1, parts: [{ kind: "text", text: "使用指南" }] });
    expect(blocks[1]).toEqual({ kind: "paragraph", parts: [
      { kind: "text", text: "請閱讀" }, { kind: "link", text: "說明", target: "README.md", relative: true },
      { kind: "text", text: " 與 " }, { kind: "link", text: "網站", target: "https://example.com", relative: false }, { kind: "text", text: "。" }] });
    expect(blocks[2]).toEqual({ kind: "item", parts: [{ kind: "link", text: "壞", target: "missing.md", relative: true }] });
    expect(blocks[3]).toEqual({ kind: "code", text: "[not](a link)" });
    expect(blocks[4]).toEqual({ kind: "paragraph", parts: [{ kind: "text", text: "<script>x</script>" }] });
  });

  it("reads tables, and a backslash before a sign as that sign", () => {
    const cell = (text: string) => text ? [{ kind: "text", text }] : [];
    const blocks = markdownBlocks("before\n| a \\| b | c |\n| --- | :-: |\n| \\<x\\> |  |\n| --- | --- |\nafter\n| no table |");
    expect(blocks[1]).toEqual({ kind: "table", head: [cell("a | b"), cell("c")], rows: [[cell("<x>"), cell("")], [cell("---"), cell("---")]] });
    expect(blocks.map((block) => block.kind)).toEqual(["paragraph", "table", "paragraph"]);
  });

  it("reads bold words, also with a link inside, and leaves every other star", () => {
    const text = (value: string) => ({ kind: "text", text: value });
    const parts = (line: string) => markdownBlocks(line)[0];
    expect(parts("這是**重點**，很**清楚**。")).toEqual({ kind: "paragraph", parts: [text("這是"), { kind: "bold", parts: [text("重點")] }, text("，很"), { kind: "bold", parts: [text("清楚")] }, text("。")] });
    expect(parts("- **[說明](README.md):** 請看")).toEqual({ kind: "item", parts: [{ kind: "bold", parts: [{ kind: "link", text: "說明", target: "README.md", relative: true }, text(":")] }, text(" 請看")] });
    expect(parts("[**a**](b.md)")).toEqual({ kind: "paragraph", parts: [{ kind: "link", text: "a", target: "b.md", relative: true }] });
    for (const line of ["2 ** 3 ** 4", "an open **star", "`a**b**c`", "****"]) expect(parts(line)).toEqual({ kind: "paragraph", parts: [text(line)] });
    expect(parts("\\**no\\**")).toEqual({ kind: "paragraph", parts: [text("**no**")] });
    expect(markdownBlocks("```\n**code**\n```")).toEqual([{ kind: "code", text: "**code**" }]);
    const shown = renderToStaticMarkup(createElement(MarkdownPreview, { source: "**<img src=x onerror=alert(1)>**" }));
    expect(shown).toContain("<strong><span>&lt;img src=x onerror=alert(1)&gt;</span></strong>");
  });

  it("keeps the place that a refused table names", () => {
    expect(parseProbeReport('{"error":"TABLE_VALUE_MISSING","where":"B7","files":[]}')).toMatchObject({ error: "TABLE_VALUE_MISSING", where: "B7" });
  });
});

describe("making a plan", () => {
  const loaded = [{ id: "p-1" }, { id: "p-2" }];
  it("waits for the project list: a chosen project with no loaded option would make the required select empty", () => {
    expect(canMakePlan({ projects: undefined, projectId: "p-1", available: true, busy: false })).toBe(false);
    expect(canMakePlan({ projects: [], projectId: "p-1", available: true, busy: false })).toBe(false);
    expect(canMakePlan({ projects: [{ id: "p-2" }], projectId: "p-1", available: true, busy: false })).toBe(false);
    expect(canMakePlan({ projects: loaded, projectId: "p-1", available: true, busy: false })).toBe(true);
  });

  it("needs a project, an available capability and no request in flight", () => {
    expect(canMakePlan({ projects: loaded, projectId: "", available: true, busy: false })).toBe(false);
    expect(canMakePlan({ projects: loaded, projectId: "p-1", available: false, busy: false })).toBe(false);
    expect(canMakePlan({ projects: loaded, projectId: "p-1", available: true, busy: true })).toBe(false);
  });
});

describe("RequestKeys", () => {
  it("replays the same content and gives changed content its own key", () => {
    const keys = new RequestKeys("web-doc");
    const first = keys.for("a.md", "text");
    expect(keys.for("a.md", "text")).toBe(first);
    const changed = keys.for("a.md", "text 2");
    expect(changed).not.toBe(first);
    keys.done();
    expect(keys.for("a.md", "text 2")).not.toBe(changed);
  });
});
