// SPDX-License-Identifier: AGPL-3.0-only
// An action whose answer was lost must not look successful, and a task sent again after that must stay one task.
import { describe, expect, it } from "vitest";
import { translator } from "./i18n";
import { RemoteApiError, RemoteClient, answerLost, type AttentionProjection, type RemoteRun, type WorkMapProjection } from "./remote-api";
import { answered, failed, settled } from "./remote-outcome";

const en = translator("en");
const zh = translator("zh-TW");
const run: RemoteRun = { run_id: "loop:1", project_id: "p", goal: "Index docs", bucket: "RUNNING", status: "RUNNING" };
const attention: AttentionProjection = { needs_attention: [], running: [run], waiting_approval: [], failed: [], completed: [], projection: "x" };
const workMap: WorkMapProjection = { projects: ["p"], tasks: [], runs: [], projection: "x", semantic_authority: "x" };
const task = { request_id: "r", task_id: "t", project_id: "p", original_intent: "count the books", classification: "INTERNAL", priority: "NORMAL" as const,
  deadline: null, created_at: "2026-12-24T00:00:00Z", stage: "DRAFT", work_kind: null, run_id: null, assignments: [], artifacts: [], receipts: [] };

describe("what an action is said to have done", () => {
  it("counts only what the Home Base said it did", () => {
    expect(answered("remote.act.pause", "PAUSED").done).toBe(true);
    for (const code of ["PAUSE_UNSUPPORTED", "CANCEL_UNSUPPORTED", "CANCEL_ACKNOWLEDGED", "JOB_ALREADY_TERMINAL", "JOB_BUSY", "SOMETHING_NEW"]) {
      expect(answered("remote.act.pause", code).done).toBe(false);
    }
    expect(answered("remote.act.cancel", "JOB_BUSY").text.render(en)).toBe("cancel: not done. A step holds the run at this moment. Try again shortly.");
    expect(answered("remote.act.cancel", "SOMETHING_NEW").text.render(en)).toContain("SOMETHING_NEW");
    expect(answered("remote.act.pause", "PAUSED").text.render(zh)).toContain("執行已暫停");
    const full = failed("remote.act.createTask", new RemoteApiError(422, "TOO_MANY_OPEN_DRAFTS"));
    expect([full.done, full.text.render(en), full.text.render(zh)]).toEqual([false, expect.stringContaining("still wait at the home computer"), expect.stringContaining("還有太多")]);
  });

  it("reports the state the Home Base shows after a lost answer, whatever was asked for", () => {
    const about = { label: "remote.act.cancel" as const, run };
    expect(failed("remote.act.cancel", new RemoteApiError(0, "X", "", "WRITE_OUTCOME_UNKNOWN")).done).toBe(false);
    const still = settled(about, attention, workMap);
    expect(still.done).toBe(false);
    expect(still.text.render(en)).toBe("The answer to “cancel” for “Index docs” was lost. The Home Base now reports: Running.");
    const ended = settled(about, { ...attention, running: [], cancelled: [{ ...run, bucket: "CANCELLED", status: "CANCELLED" }] }, workMap);
    expect(ended.text.render(en)).toContain("now reports: Cancelled");
    expect(settled(about, { ...attention, running: [] }, workMap).text.render(en)).toContain("not in the list of runs");
  });

  it("says whether a sent task arrived", () => {
    const about = { label: "remote.act.createTask" as const, task: { project: "p", words: "count the books " } };
    expect(settled(about, attention, { ...workMap, tasks: [task] }).text.render(en)).toContain("did arrive");
    expect(settled(about, attention, workMap).text.render(en)).toContain("You can send it again");
    const kept = settled(about, attention, { ...workMap, tasks: [{ ...task, original_intent: null }] });
    expect(kept.text.render(en)).toContain("cannot tell whether the task arrived");
    expect(kept.text.render(zh)).toContain("無法判斷");
    expect(settled(about, attention, { ...workMap, tasks: [{ ...task, project_id: "other" }] }).text.render(zh)).toContain("清單中也沒有");
  });
});

describe("a task sent again after its answer was lost", () => {
  function client(answers: (() => Promise<Response>)[]) {
    const ids: string[] = [];
    const fetcher = (async (_url: RequestInfo | URL, init?: RequestInit) => {
      ids.push((JSON.parse(String(init?.body)) as { intent_id: string }).intent_id);
      return (answers.shift() as () => Promise<Response>)();
    }) as typeof fetch;
    return { ids, remote: new RemoteClient({ actor: "a", proof: "p" }, fetcher) };
  }
  const lost = () => Promise.reject(new TypeError("Failed to fetch"));
  const ok = async () => new Response(JSON.stringify({ intent_id: "x", outcome: "SUBMITTED" }));
  const refused = async () => new Response(JSON.stringify({ detail: "TASK_REFUSED" }), { status: 403 });

  it("keeps its intent id while the words are the same, and takes a new one after an answer", async () => {
    const { ids, remote } = client([lost, ok, ok]);
    const error = await remote.startTask("p", "count the books").catch((reason: unknown) => reason);
    expect(answerLost(error)).toBe(true);
    await remote.startTask("p", "count the books");
    await remote.startTask("p", "count the books");
    expect(ids[1]).toBe(ids[0]);
    expect(ids[2]).not.toBe(ids[1]);
  });

  it("takes a new intent id for other words and after a refusal", async () => {
    const { ids, remote } = client([lost, ok, refused, ok]);
    await remote.startTask("p", "one").catch(() => undefined);
    await remote.startTask("p", "two");
    await remote.startTask("p", "three").catch(() => undefined);
    await remote.startTask("p", "three");
    expect(new Set(ids).size).toBe(4);
  });
});
