// SPDX-License-Identifier: AGPL-3.0-only
// The schedule form as it is sent, the short list of what comes next, and the dossier of a research campaign.
import { describe, expect, it } from "vitest";
import { translator } from "./i18n";
import { addEvidence, asEvidence, dossierKind, hasQuote, sameDossier, tidy, type Passage } from "./research-api";
import { ruleText } from "./schedule-view";
import { formReady, newForm, scheduleBody, soon, type Schedule } from "./schedules-api";
import type { KindField, WorkKindView } from "./work-kinds";

const form = { ...newForm("CHECK_LINKS", "Asia/Taipei"), title: " Weekly check " };

describe("the schedule form", () => {
  it("sends only what belongs to the chosen trigger", () => {
    const left = { ...form, weekdays: [4, 0], on: "2027-01-05", document: "d1" };
    expect(scheduleBody({ ...left, repeat: "WEEKLY" }, {})).toMatchObject({ title: "Weekly check", weekdays: [0, 4], on: null, document_id: null, wait_hours: 24, max_requests: null });
    expect(scheduleBody({ ...left, repeat: "ONCE" }, {})).toMatchObject({ weekdays: [], on: "2027-01-05" });
    expect(scheduleBody({ ...left, trigger: "DOCUMENT" }, {})).toMatchObject({ repeat: "", at: "", time_zone: "", document_id: "d1", weekdays: [] });
  });

  it("is ready only with everything the server needs", () => {
    expect(formReady(form)).toBe(true);
    for (const change of [{ title: " " }, { at: "" }, { zone: "" }, { repeat: "WEEKLY" as const }, { repeat: "ONCE" as const }, { trigger: "DOCUMENT" as const }, { wait: "0" }, { wait: "721" }, { max: "1.5" }])
      expect(formReady({ ...form, ...change })).toBe(false);
  });
});

const schedule = (id: string, change: Partial<Schedule>): Schedule => ({ id, status: "ACTIVE", next_run_at: null, history: [], project_archived: false, ...change }) as Schedule;

describe("what is shown of a schedule", () => {
  it("lists waiting requests first, then the next times", () => {
    const waiting = schedule("w", { status: "ENDED", history: [{ state: "ASKED" }] as Schedule["history"] });
    const items = [schedule("late", { next_run_at: "2027-01-03T00:00:00Z" }), schedule("soon", { next_run_at: "2027-01-02T00:00:00Z" }), schedule("none", {}), waiting, schedule("gone", { next_run_at: "2027-01-01T00:00:00Z", project_archived: true })];
    expect(soon(items).map((item) => item.id)).toEqual(["w", "soon", "late"]);
  });

  it("says its rule in both languages", () => {
    const rule = { repeat: "WEEKLY" as const, at: "08:00", zone: "Asia/Taipei", weekdays: [3, 0], on: null };
    expect(ruleText(translator("en"), { rule, document_title: null })).toBe("Every Monday, Thursday at 08:00 (Asia/Taipei)");
    expect(ruleText(translator("zh-TW"), { rule: null, document_title: "手冊" })).toBe("「手冊」每次有新版本時");
  });
});

const field = (name: string, kind: KindField["kind"], columns: string[] = []): KindField => ({ name, kind, label: { zh: name, en: name }, maximum: 9, help: null, required: false, formats: [], choices: [],
  columns: columns.map((one) => ({ name: one, label: { zh: one, en: one }, choices: [], required: false, maximum: 99 })) });
const report = { id: "RESEARCH_REPORT", inputs: [field("question", "TEXT"), field("criteria", "TEXT"), field("hypotheses", "TABLE", ["key", "statement"]), field("documents", "DOCUMENTS"), field("evidence", "TABLE", ["quote"]), field("discussion", "TEXT"), field("language", "CHOICE")] } as unknown as WorkKindView;
const passage: Passage = { hypothesis: "H1", quote: "compost beds were wetter", terms: ["compost"], anchor: { document_id: "b", version: 2, title: "B", place: "lines 1-2", passage: 4 } };
const dossier = { documents: [{ document_id: "a", version: 1 }, { document_id: "b", version: 2 }], evidence: [{ quote: "" }] };

describe("the dossier", () => {
  it("leaves the question to the goal, and asks for quotes only after it was made", () => {
    expect(dossierKind([report], true)?.inputs.map((item) => item.name)).toEqual(["hypotheses", "documents", "language"]);
    expect(dossierKind([report], false)?.inputs.map((item) => item.name)).toEqual(["hypotheses", "documents", "evidence", "discussion", "language"]);
    expect(dossierKind([], true)).toBeUndefined();
  });

  it("numbers a new hypothesis and never copies a judgement to a new quote", () => {
    const before = { hypotheses: [{ key: "H1", statement: "a" }], evidence: [{ quote: "x", stance: "FOR" }] };
    const after = tidy(before, { hypotheses: [...before.hypotheses, { key: "H1", statement: "" }], evidence: [...before.evidence, { quote: "", stance: "FOR" }] });
    expect(after.hypotheses).toMatchObject([{ key: "H1" }, { key: "H2" }]);
    expect(after.evidence).toMatchObject([{ stance: "FOR" }, { stance: "OPEN" }]);
    expect(tidy(after, { ...after, evidence: [{ quote: "x", stance: "FOR" }, { quote: "", stance: "AGAINST" }] }).evidence).toMatchObject([{ stance: "FOR" }, { stance: "AGAINST" }]);
  });

  it("takes a found passage over with its place and without a judgement", () => {
    const row = asEvidence(passage, dossier);
    expect(row).toMatchObject({ document: "D2", passage: "4", stance: "OPEN" });
    const next = addEvidence(dossier, row ?? {});
    expect(next.evidence).toHaveLength(1);
    expect(hasQuote(next, row ?? {})).toBe(true);
    expect(asEvidence({ ...passage, anchor: { ...passage.anchor, version: 3 } }, dossier)).toBeNull();
  });

  it("is the same when only empty rows differ", () => {
    expect(sameDossier(report, dossier, { ...dossier, evidence: [] })).toBe(true);
    expect(sameDossier(report, dossier, { ...dossier, discussion: "x" })).toBe(false);
  });
});
