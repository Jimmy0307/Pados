// SPDX-License-Identifier: AGPL-3.0-only
// No raw server code reaches a person: every status the database schema allows, every event the server records and every
// outcome it reports has words in both languages, and the pages show codes only through the components that use them.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { hasMessage, LocaleContext, translator } from "./i18n";
import { codesEn, codesZhTW } from "./i18n/codes";
import { ServerText, StatusLabel, statusText, statusTone } from "./status-label";
import { workerReasonKey } from "./worker-reason";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));

function pythonFiles(folder: string): string[] {
  return readdirSync(join(ROOT, folder), { recursive: true, encoding: "utf8" }).filter((name) => name.endsWith(".py")).map((name) => readFileSync(join(ROOT, folder, name), "utf8"));
}

const quoted = (text: string): string[] => [...text.matchAll(/['"]([A-Z][A-Z_]+)['"]/g)].map((found) => found[1]);

/** ``CHECK (… status IN ('A', 'B'))`` of every migration. */
function schemaCodes(): Set<string> {
  const lists = /(?:\w*status|severity|risk_level|classification|decision)\s+IN\s*\(([^()]*)\)/gi;
  return new Set(pythonFiles("migrations").flatMap((source) => [...source.matchAll(lists)].flatMap((found) => quoted(found[1]))));
}

// Results of single files in ``pados lifecycle`` and its ledger: the command line and its receipts only, on no page.
const COMMAND_LINE_ONLY = /^(?:StageStatus|ItemStatus|RecoveryStatus|PayloadState)$/;

/** The members of the server's enumerations of states (class …Status, …State, …Health, …Outcome, …Pressure). */
function enumCodes(folder: string): Set<string> {
  const classes = /class (\w*(?:Status|State|Health|Outcome|Pressure|Availability))\(StrEnum\):([\s\S]*?)(?=\n\S)/g;
  return new Set(pythonFiles(folder).flatMap((source) => [...source.matchAll(classes)].filter((found) => !COMMAND_LINE_ONLY.test(found[1])).flatMap((found) => [...found[2].matchAll(/^\s+[A-Z_]+ = "([A-Z_]+)"/gm)].map((member) => member[1]))));
}

/** The first text argument of the calls that write an event. */
function eventCodes(): Set<string> {
  const calls = /(?:append_sync_event|_event|_captured|record_event)\((?:[^()"]|\([^()]*\))*"([A-Z][A-Z_]{5,})"/g;
  const audit = readFileSync(join(ROOT, "src/pados/identity/audit.py"), "utf8");
  const types = /class EventType\(StrEnum\):([\s\S]*?)(?=\n\S)/.exec(audit)?.[1] ?? "";
  return new Set([...["src/pados/control", "src/pados/loop", "src/pados/worker", "src/pados/project_goal"].flatMap(pythonFiles).flatMap((source) => [...source.matchAll(calls)].map((found) => found[1])), ...quoted(types)]);
}

const without = (codes: Iterable<string>, prefix: string): string[] => [...codes].filter((code) => !hasMessage(`${prefix}.${code}`)).sort();

describe("the words for the server's codes", () => {
  it("cover every status, severity and decision of the database schema", () => {
    const codes = schemaCodes();
    expect(codes.size).toBeGreaterThan(80);
    expect(without(codes, "code")).toEqual([]);
  });

  it("cover the states that health, storage, computers and extensions report", () => {
    const codes = ["src/pados/operability", "src/pados/lifecycle", "src/pados/compute_node", "src/pados/enterprise", "src/pados/loop", "src/pados/worker"].flatMap((folder) => [...enumCodes(folder)]);
    expect(codes.length).toBeGreaterThan(50);
    expect(without(codes, "code")).toEqual([]);
  });

  it("cover every event of the project log and of the security record", () => {
    const codes = eventCodes();
    expect(codes.size).toBeGreaterThan(40);
    expect(without(codes, "event")).toEqual([]);
  });

  it("are words: no message for a code is a code again, and the Chinese ones are Chinese", () => {
    for (const catalogue of [codesEn, codesZhTW]) expect(Object.entries(catalogue).filter(([, text]) => /[A-Z]_|^[A-Z]{3,}$/.test(text))).toEqual([]);
    expect(Object.entries(codesZhTW).filter(([, text]) => !/[\u4e00-\u9fff]/.test(text))).toEqual([]);
  });
});

describe("the status label", () => {
  const html = (value: string | null, locale: "en" | "zh-TW" = "zh-TW"): string =>
    renderToStaticMarkup(createElement(LocaleContext.Provider, { value: locale }, createElement(StatusLabel, { value })));

  it("shows words and keeps the code in the tooltip", () => {
    expect(html("FAILED_TERMINAL")).toBe('<span class="control-status control-status-error" data-code="FAILED_TERMINAL" title="FAILED_TERMINAL">失敗，無法繼續</span>');
    expect(html("completed", "en")).toContain(">Completed</span>");
    expect(html(null, "en")).toContain('title="UNKNOWN">Not known<');
  });

  it("says that a code it does not know is another state; it neither hides nor guesses it", () => {
    expect(html("BRAND_NEW_STATE", "en")).toContain('title="BRAND_NEW_STATE">Another state<');
    expect(statusTone("BRAND_NEW_STATE")).toBe("unknown");
  });

  it("does not colour a negative state as good", () => {
    expect(["UNAVAILABLE", "UNAUTHORIZED", "UNVERIFIED", "NOT_CONFIGURED", "INACTIVE", "NOT_READY"].map(statusTone)).not.toContain("ok");
    expect(["COMPLETED", "READY", "APPROVED", "VERIFIED"].map(statusTone)).toEqual(["ok", "ok", "ok", "ok"]);
    expect(["PENDING_HUMAN_AUTHORIZATION", "READY_FOR_ROUTING", "PARTIALLY_COMPLETED"].map(statusTone)).toEqual(["warning", "warning", "warning"]);
  });

  it("does not colour something that is set up as an error", () => {
    expect(["CONFIGURED", "CONFIG_ERROR", "CONFIGURED_FILE_DAMAGED", "NOT_CONFIGURED"].map(statusTone)).toEqual(["ok", "error", "error", "unknown"]);
  });

  it("keeps a sentence of the server and puts a bare code into words", () => {
    const text = (value: string): string => renderToStaticMarkup(createElement(ServerText, { value }));
    expect(text("Checked by hand")).toBe("Checked by hand");
    expect(text("NODE_OFFLINE")).toBe('<span data-code="NODE_OFFLINE" title="NODE_OFFLINE">這台電腦沒有回應</span>');
    expect(text("NOT_IN_THE_CATALOGUE")).toBe("<code>NOT_IN_THE_CATALOGUE</code>");
    expect(statusText(translator("en"), "timed-out")).toBe("Timed out");
  });
});

// A status that a page puts on the screen by itself: {x.status}, `… ${x.state}`.
const RAW = />\s*\{[\w.?!]*\.(?:status|state|decision|severity|risk_level|classification|outcome|event_type|verification_status|approval_status|pressure|policy_status)\}|\? [^{}<>]*(?:<[^<>]*>)? : [\w.]*\.(?:status|state|decision|severity)\}/;

// What a call is for and why something is so are codes or English texts of the server as well, wherever they stand in a
// line: ``<small>{x.provider} · {x.purpose}</small>``. An attribute (``title={x.reason}``) and ``<code>`` beside the words
// are the places for the raw text.
const RAW_TEXT = /(?<![=$\w(]|<code>)\{[^{}"'`]*\.(?:purpose|reason|error_code)\}/;
const isRaw = (line: string): boolean => RAW.test(line) || RAW_TEXT.test(line);

/** What the server says a model call is for: ``PURPOSE = "…"``, ``purpose="…"``, a measurement and the measured intents. */
function purposeCodes(): Set<string> {
  const sources = ["chat", "factory_desk", "graph", "model_measurements", "runtime_plane", "work_management", "cli", "providers"].flatMap((name) => pythonFiles(`src/pados/${name}`));
  const named = sources.flatMap((source) => [...source.matchAll(/^(?:\w+, )?\w*PURPOSE = (.+)$|purpose=("[A-Z_]+")|Demand\([^()]*?("[A-Z_]+"), hold/gm)].flatMap((found) => quoted(found[1] ?? found[2] ?? found[3])));
  const intents = sources.flatMap((source) => [.../class ExecutionIntent\(StrEnum\):([\s\S]*?)(?=\n\S)/.exec(source)?.[1].matchAll(/= "([A-Z_]+)"/g) ?? []].map((found) => found[1]));
  return new Set([...named, ...intents]);
}

describe("the pages", () => {
  const sources = import.meta.glob(["./*.tsx", "!./*.test.tsx"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;

  it("find a raw status when there is one", () => {
    expect(RAW.test("<dd>{approval.status}</dd>")).toBe(true);
    expect(RAW.test("<span>{x.text ? textOf(t, x.text) : x.status}</span>")).toBe(true);
    expect(RAW.test("<StatusLabel value={approval.status} />")).toBe(false);
  });

  it("find a raw purpose or reason, also in the middle of a line", () => {
    expect(isRaw("<small>{ticket.provider_id} · {ticket.purpose}{ticket.gpu ? `x` : ``}</small>")).toBe(true);
    expect(isRaw("<small>{item.reason}</small>")).toBe(true);
    expect(isRaw("<small>{x.known ? t(x.known) : x.reason}</small>")).toBe(true);
    expect(isRaw("<small>{item.reason && item.reason}</small>")).toBe(true);
    expect(isRaw("<span title={ticket.purpose}>{purposeText(t, ticket.purpose)}</span>")).toBe(false);
    expect(isRaw("{t(reasonKey(item.code))} <code>{item.error_code}</code>")).toBe(false);
  });

  it("have words for everything a model call is for", () => {
    const codes = purposeCodes();
    expect([...codes]).toEqual(expect.arrayContaining(["CHAT", "CHAT_SUMMARY", "MEASUREMENT", "MAKE_PICTURE", "TEXT_SUMMARY", "TASK_SUGGESTION"]));
    expect(without(codes, "usage.purpose")).toEqual([]);
  });

  it("put the reason why a program is not there into words, whatever it is", () => {
    const words = (reason: string) => { const key = workerReasonKey(reason); return key && translator("en")(key); };
    expect(words("executable not found")).toBe("The program was not found on this computer.");
    expect(words("[WinError 5] D:/tools/x.cmd")).toBe("The check of the program failed.");
    expect(words("")).toBeNull();
  });

  it("put no server status on the screen without its words", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(50);
    const found = Object.entries(sources).flatMap(([name, source]) => source.split("\n").flatMap((line, index) => (isRaw(line) ? [`${name}:${index + 1}`] : [])));
    expect(found).toEqual([]);
  });

  it("write dates in the page's language, never in the browser's", () => {
    const found = Object.entries(sources).filter(([, source]) => /toLocale(?:Date|Time)?String\(\s*\)/.test(source)).map(([name]) => name);
    expect(found).toEqual([]);
  });
});
