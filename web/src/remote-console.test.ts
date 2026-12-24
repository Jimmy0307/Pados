// SPDX-License-Identifier: AGPL-3.0-only
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LocaleContext, translator } from "./i18n";
import { RemoteClient, projectsOf, unseen, type AttentionProjection, type RemoteRun, type RemoteTaskProjection, type WorkMapProjection } from "./remote-api";
import { ActionsView, AttentionView, REMOTE_VIEWS, TaskAssignmentView } from "./remote-console";
import { JobsView, NodesView, ProjectsView, WorkMapView } from "./remote-work";
const en = translator("en");
const zh = translator("zh-TW");

/** The existing English assertions render with the English locale; the zh-TW default has its own test below. */
function renderEn(element: ReactElement): string {
  return renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
}


const waiting: RemoteRun = { run_id: "run-w", project_id: "proj-a", goal: "Tighten README", bucket: "WAITING_APPROVAL",
  progress_status: "VERIFIED", semantic_commit_status: "NOT_COMMITTED", approval_ref: "appr-1" };
const failed: RemoteRun = { run_id: "run-f", project_id: "proj-b", goal: "Fix build", bucket: "FAILED", progress_status: "FAILED" };
const running: RemoteRun = { run_id: "run-r", project_id: "proj-a", goal: "Index docs", bucket: "RUNNING", progress_status: "WORKING", status: "RUNNING", controls: ["pause", "cancel"] };
const view: AttentionProjection = { needs_attention: [waiting, failed], running: [running], waiting_approval: [waiting],
  failed: [failed], completed: [], projection: "PADOS_READ_MODEL_NOT_AUTHORITY" };
const draft: RemoteTaskProjection = { request_id: "req-1", task_id: "task-1", project_id: "proj-a", original_intent: "Prepare and verify the memo",
  classification: "INTERNAL", priority: "HIGH", deadline: null, created_at: "2026-10-05T00:00:00Z", stage: "DRAFT", work_kind: null,
  run_id: null, assignments: [], artifacts: [], receipts: [] };
const accepted: RemoteTaskProjection = { ...draft, request_id: "req-2", task_id: "task-2", stage: "RESULT_ACCEPTED", run_id: "loop:1",
  work_kind: { id: "pados.fake.report", label: { en: "Write a report", "zh-TW": "撰寫報告" } },
  assignments: [{ job_id: "job-1", step: "Draft the report", worker_id: "worker-7", worker_type: "OLLAMA", capability: "DOCUMENT_ANALYSIS",
    status: "SUCCEEDED", error_code: null, queued_at: null, started_at: null, completed_at: "2026-10-05T01:00:00Z" }],
  artifacts: [{ name: "report.md", sha256: "a".repeat(64) }, { name: null, sha256: "b".repeat(64) }], receipts: [{ receipt_id: "receipt-1" }] };
const workMap: WorkMapProjection = { projects: ["proj-a"], project_names: { "proj-a": "Library work" }, tasks: [draft], runs: [],
  projection: "REBUILDABLE_PADOS_PROJECTION_NOT_AUTHORITY", semantic_authority: "PADOS_HOME_BASE" };

describe("remote console", () => {
  it("has the six mobile control views", () => {
    expect(REMOTE_VIEWS.map((v) => en(v.label))).toEqual(["Map", "Tasks", "Jobs", "Projects", "Attention", "Actions"]);
    expect(REMOTE_VIEWS.map((v) => zh(v.label))).toEqual(["心智圖", "任務", zh("remote.jobs"), zh("remote.projects"), "待注意", "動作"]);
  });

  it("renders the attention projection buckets", () => {
    const html = renderEn(createElement(AttentionView, { view }));
    for (const title of ["Needs attention", "Running", "Waiting approval", "Failed", "Completed"]) expect(html).toContain(title);
    expect(html).toContain("Tighten README");
    expect(html).toContain("Nothing here.");
  });

  it("lists notifications, marks the new ones and says that nothing is pushed", () => {
    const item = (id: string, created_at: string) => ({ notification_id: id, kind: "UPLOAD_QUARANTINED" as const, project_id: "proj-a",
      subject_id: "stg-1", detail: { title: "tool.exe" }, created_at });
    const items = [item("nf-2", "2026-12-24T02:00:00+00:00"), item("nf-1", "2026-12-24T01:00:00+00:00")];
    const fresh = new Set(unseen(items, "2026-12-24T01:00:00+00:00").map((n) => n.notification_id));
    expect([...fresh]).toEqual(["nf-2"]);
    const html = renderEn(createElement(AttentionView, { view, notifications: items, fresh }));
    expect(html).toContain("An uploaded file is in quarantine");
    expect(html.split(">New<")).toHaveLength(2);
    expect(html).toContain("PADOS sends no push message or e-mail");
  });

  it("offers approve/reject only for pending decisions", () => {
    const html = renderEn(createElement(ActionsView, { view }));
    expect(html).toContain("Approve");
    expect(html).toContain("Reject");
    expect(html).not.toContain("Fix build");
  });

  it("says in zh-TW, by default, that an approval covers only the exact candidate shown", () => {
    const html = renderToStaticMarkup(createElement(ActionsView, { view }));
    expect(html).toContain("核准只適用於畫面上這一個候選結果");
    expect(html).toContain("只能使用一次的證明");
    expect(html).toContain("未記錄到專案");
    expect(html).toContain(">核准</button>");
  });

  it("offers pause and cancel only where the Home Base said it accepts them", () => {
    const html = renderEn(createElement(JobsView, { view, onControl: () => undefined }));
    expect(html.match(/>Cancel</g)?.length).toBe(1);
    expect(html.match(/>Pause</g)?.length).toBe(1);
    const refused = { ...view, running: [{ ...running, controls: [] }] };
    expect(renderEn(createElement(JobsView, { view: refused, onControl: () => undefined }))).not.toContain(">Cancel<");
    const older = { ...view, running: [{ ...running, controls: undefined }] };  // no answer about it is no permission
    expect(renderEn(createElement(JobsView, { view: older, onControl: () => undefined }))).not.toContain(">Pause<");
  });

  it("shows stopped and cancelled runs, project names, and that nothing is resumed from here", () => {
    const paused: RemoteRun = { ...running, run_id: "loop:9", goal: "", bucket: "STOPPED", status: "PAUSED", controls: ["cancel"] };
    const all = { ...view, stopped: [paused], cancelled: [{ ...failed, run_id: "loop:8", bucket: "CANCELLED" as const, status: "CANCELLED" }],
      project_names: { "proj-a": "Library work", "proj-b": "Garden" } };
    const html = renderEn(createElement(JobsView, { view: all, onControl: () => undefined, onProject: () => undefined }));
    expect(html).toContain("Library work");
    expect(html).toContain("Title kept at the home computer");
    expect(html).toContain("Continue it in the Control Center");
    expect(html).toContain("Cancelled");
    expect(html).not.toMatch(/>Resume</);
    expect(html).not.toContain("loop:9 ");
    const one = renderEn(createElement(JobsView, { view: all, project: "proj-b" }));
    expect(one).not.toContain("Index docs");
    expect(one).toContain("Fix build");
  });

  it("disables the buttons while the Home Base is not reached or an action runs", () => {
    for (const state of [{ offline: true }, { busy: true }]) {
      const html = renderEn(createElement(JobsView, { view, onControl: () => undefined, ...state }));
      expect(html.match(/<button[^>]*disabled=""/g)?.length).toBe(2);
    }
  });

  it("lists every project of the actor, also one without runs, and shows node health without endpoints", () => {
    expect(projectsOf(view).map((p) => p.project_id)).toEqual(["proj-a", "proj-b"]);
    expect(renderEn(createElement(ProjectsView, { view }))).toContain("1 waiting");
    const named = renderEn(createElement(ProjectsView, { view: { ...view, project_names: { "proj-c": "Empty one" } }, projects: ["proj-c"] }));
    expect(named).toContain("Empty one");
    const nodes = renderEn(createElement(NodesView, { nodes: { status: "OK", model_endpoints_exposed: false,
      nodes: [{ node_id: "n1", node_name: "rtx-node", state: "ONLINE", stale: false, authorized: true }] } }));
    expect(nodes).toContain("rtx-node");
    expect(nodes).not.toContain("11434");
    expect(nodes).toContain('data-code="ONLINE"');
    const old = renderEn(createElement(NodesView, { nodes: { status: "OK", model_endpoints_exposed: false,
      nodes: [{ node_id: "n1", node_name: "rtx-node", state: "ONLINE", stale: true, authorized: true }] } }));
    expect(old).not.toContain("ONLINE"); // an old check says nothing about now
    expect(old).toContain('data-code="UNKNOWN"');
    expect(old).toContain("stale");
    const none = renderEn(createElement(NodesView, { nodes: { status: "COMPUTE_NODES_NOT_CONFIGURED", model_endpoints_exposed: false, nodes: [] } }));
    expect(none).toContain("Work runs on the Home Base");
    expect(none).not.toContain("COMPUTE_NODES");
  });

  it("sends intent only: START_TASK body has no context or history", async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ intent_id: "x", outcome: "SUBMITTED", ledger_entry_hash: "h" })));
    const client = new RemoteClient({ actor: "owner", proof: "p" }, fetcher as unknown as typeof fetch);
    await client.startTask("proj-a", "summarise status");
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/remote/v1/intents");
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    expect(Object.keys(body).sort()).toEqual(["human_message", "intent_id", "intent_type", "project_id"]);
    expect((init.headers as Record<string, string>)["X-PADOS-Remote-Actor"]).toBe("owner");
  });

  it("shows a new task as a draft with its next step, and no line for what nobody recorded", () => {
    const html = renderEn(createElement(WorkMapView, { projection: workMap, selectedId: "task-1", onSelect: () => undefined }));
    expect(html).toContain("PADOS WORK MAP");
    expect(html).toContain("Prepare and verify the memo");
    expect(html).toContain("Library work");
    expect(html).toContain("choose the kind of work");
    for (const absent of ["Jobs</dt>", "Files made", "Receipts", "Kind of work</dt>", "Deadline"]) expect(html).not.toContain(absent);
    expect(html).not.toMatch(/not assigned|not allocated|not recorded|none recorded/i);
  });

  it("shows the stored jobs, files and receipts of a task, and says when a name stays at home", () => {
    const props = { projection: { ...workMap, tasks: [accepted] }, selectedId: "task-2", onSelect: () => undefined };
    const html = renderEn(createElement(WorkMapView, props));
    for (const shown of ["Result accepted", "Write a report", "Draft the report", "Local model", "worker-7", "report.md", "aaaaaaaaaaaa…", "Name kept at the home computer", "receipt-1"]) expect(html).toContain(shown);
    const chinese = renderToStaticMarkup(createElement(WorkMapView, props));
    for (const shown of ["結果已接受", "撰寫報告", "檔名留在家中的電腦"]) expect(chinese).toContain(shown);
  });

  it("says of a project whose level keeps its texts at home that they stay there, and shows no empty line for them", () => {
    const names = { "proj-a": null, "proj-abcdefgh": "Open work" };
    const closed: RemoteTaskProjection = { ...accepted, original_intent: null, artifacts: [{ name: null, sha256: "b".repeat(64) }],
      assignments: [{ ...accepted.assignments[0], step: null }], more_not_listed: true };
    const map = { projection: { ...workMap, project_names: names, tasks: [closed] }, selectedId: "task-2", onSelect: () => undefined };
    const html = renderEn(createElement(WorkMapView, map));
    for (const words of ["Words kept at the home computer", "Project proj-a… (name kept at the home computer)", "Not all listed"]) expect(html).toContain(words);
    expect(renderToStaticMarkup(createElement(WorkMapView, map))).toContain("文字留在家中的電腦");
    const jobs = renderEn(createElement(JobsView, { view: { ...view, project_names: names, running: [{ ...running, goal: null }] } }));
    expect(jobs).toContain("Title kept at the home computer");
    expect(jobs).toContain("name kept at the home computer");
    expect(renderEn(createElement(TaskAssignmentView, { tasks: [closed], projects: ["proj-a"], names, onCreate: async () => true }))).toContain("Words kept at the home computer");
    expect(renderEn(createElement(WorkMapView, { ...map, projection: { ...map.projection, tasks: [accepted] } }))).not.toContain("Not all listed");
  });

  it("offers intent, project, priority, and optional deadline in task creation, and says it arrives as a draft", () => {
    const html = renderEn(createElement(TaskAssignmentView, { tasks: workMap.tasks, projects: workMap.projects, names: workMap.project_names, onCreate: async () => true }));
    for (const shown of ["What should be done?", "Project", "Priority", "Deadline", "Library work", "arrives as a draft"]) expect(html).toContain(shown);
  });

  const challenge = {
    challenge_id: "c-1", expires_at: "2026-10-07T00:00:00Z", binding_digest: "b".repeat(64),
    binding: { action: "APPROVE", project_id: "proj-a", task_id: "run-w", goal_id: null, candidate_id: "run-w",
      candidate_digest: "d".repeat(64), classification: "INTERNAL", expected_scope_version: 3, kind: "PRODUCT_RUN" },
    public_key: { challenge: "AAAA", rpId: "localhost", timeout: 120000, userVerification: "required",
      allowCredentials: [{ type: "public-key", id: "Y3JlZA" }] },
  };
  const assertion = { credential_id: "Y3JlZA", client_data_json: "e30", authenticator_data: "AA", signature: "AA" };

  function stepUpFetcher(binding = challenge.binding) {
    return vi.fn(async (url: string) => {
      const path = String(url);
      if (path.endsWith("/sessions")) return new Response(JSON.stringify({ session_handle: "h".repeat(43) }));
      if (path.endsWith("/step-up")) return new Response(JSON.stringify({ ...challenge, binding }));
      if (path.endsWith("/verify")) return new Response(JSON.stringify({ proof_ref: "step-up-proof:1" }));
      return new Response(JSON.stringify({ intent_id: "x", outcome: "COMMITTED", ledger_entry_hash: "h" }));
    });
  }

  it("approve runs a fresh step-up bound to the presented candidate and sends the single-use proof", async () => {
    const fetcher = stepUpFetcher();
    const authenticator = vi.fn(async () => assertion);
    const client = new RemoteClient({ actor: "owner", proof: "p" }, fetcher as unknown as typeof fetch);
    const outcome = await client.decide(waiting, "approve", authenticator);
    expect(outcome.outcome).toBe("COMMITTED");
    const urls = fetcher.mock.calls.map((call) => String((call as unknown as [string])[0]));
    expect(urls).toEqual(["/remote/v1/sessions", "/remote/v1/approvals/appr-1/step-up",
      "/remote/v1/approvals/appr-1/step-up/c-1/verify", "/remote/v1/approvals/appr-1/approve"]);
    expect(authenticator).toHaveBeenCalledWith(challenge.public_key);
    const stepUp = (fetcher.mock.calls[1] as unknown as [string, RequestInit])[1];
    expect(JSON.parse(String(stepUp.body))).toEqual({ action: "APPROVE" });  // no client-chosen binding
    const [, init] = fetcher.mock.calls[3] as unknown as [string, RequestInit];
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    expect(body.target_run_id).toBe("run-w");
    expect(body.step_up_proof).toBe("step-up-proof:1");
    expect((init.headers as Record<string, string>)["X-PADOS-Remote-Session"]).toBe("h".repeat(43));
  });

  it("refuses a challenge bound to another candidate and a declined confirmation", async () => {
    const authenticator = vi.fn(async () => assertion);
    const swapped = stepUpFetcher({ ...challenge.binding, candidate_id: "other", task_id: "other" });
    await expect(new RemoteClient({ actor: "owner", proof: "p" }, swapped as unknown as typeof fetch)
      .decide(waiting, "approve", authenticator)).rejects.toThrow("STEP_UP_BINDING_MISMATCH");
    const declined = stepUpFetcher();
    await expect(new RemoteClient({ actor: "owner", proof: "p" }, declined as unknown as typeof fetch)
      .decide(waiting, "approve", authenticator, () => false)).rejects.toThrow("STEP_UP_DECLINED");
    expect(authenticator).not.toHaveBeenCalled();
    expect(declined.mock.calls.some((call) => String((call as unknown as [string])[0]).endsWith("/approve"))).toBe(false);
  });
});

describe("remote endpoint configuration", () => {
  it("uses the configured Home Base origin without storing the access proof", async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ projection: "ok" })));
    const client = new RemoteClient({ actor: "owner", proof: "private-proof" }, fetcher as unknown as typeof fetch,
      "https://home-base.example");
    await client.workMap();
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://home-base.example/remote/v1/work-map");
    expect(JSON.stringify({ url, body: init.body })).not.toContain("private-proof");
    expect((init.headers as Record<string, string>)["X-PADOS-Remote-Proof"]).toBe("private-proof");
  });

  it("rejects insecure remote endpoints", () => {
    expect(() => new RemoteClient({ actor: "owner", proof: "p" }, fetch, "http://home-base.example"))
      .toThrow("REMOTE_ENDPOINT_INVALID");
  });
});

describe("connectivity banner", () => {
  it("never presents transport loss as Home Base failure", async () => {
    const { deriveBanner } = await import("./remote-api");
    const { ConnectivityBanner } = await import("./remote-console");
    expect(deriveBanner({ browserOnline: false, reachable: false }, en).text).toContain("DISCONNECTED");
    expect(deriveBanner({ browserOnline: true, reachable: false }, en).text).toContain("RECONNECTING");
    const wanDown = deriveBanner({ browserOnline: true, reachable: true,
      connectivity: { home_base: "RUNNING", links: { WAN: { link: "WAN", state: "OFFLINE" } } } }, en);
    expect(wanDown.text).toBe("HOME BASE RUNNING / WAN OFFLINE");
    expect(deriveBanner({ browserOnline: true, reachable: true, connectivity: null }, en).text)
      .toBe("HOME BASE ONLINE / REMOTE CONNECTED");
    for (const banner of [wanDown, deriveBanner({ browserOnline: true, reachable: false }, en)]) {
      const html = renderEn(createElement(ConnectivityBanner, { banner, lastSync: "10:00" }));
      expect(html).not.toMatch(/dead|failed|down/i);
      expect(html).toContain("not cached on this device");
    }
  });
});
