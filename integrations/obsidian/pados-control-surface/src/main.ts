// SPDX-License-Identifier: AGPL-3.0-only
// PADOS in Obsidian. The plugin has no authority of its own: it calls the control API of the PADOS on this computer, which
// decides. It can ask PADOS to refresh the project's notes, list what waits for a decision, and submit a work request.
// It decides nothing: a decision is made where PADOS says it is made.
//
// The control token is typed by the person, kept in memory until Obsidian closes, and sent to this computer only. It is
// never written to a note, to the plugin's data file or to a log. Requests go through Obsidian's requestUrl, because PADOS
// does not accept calls from other web origins and Obsidian's window is one.
import { App, Modal, Notice, Plugin, requestUrl } from "obsidian";
import type { ObsidianElement } from "obsidian";

type PadosSettings = { apiBaseUrl: string; projectId: string };
type Project = { id: string; name: string };
type Decision = { id: string; title: string; kind: string; where: string; project_name: string | null; commands: string[] };
type VaultState = { state: string; vault: string | null; setting: string };
type ExportReport = { folder: string; written: number; unchanged: number; removed: number; skipped: { path: string; reason: string }[] };

const DEFAULT_SETTINGS: PadosSettings = { apiBaseUrl: "http://127.0.0.1:8088", projectId: "" };
const WHERE: Record<string, string> = {
  CONTROL_CENTER: "PADOS 控制中心 Control Center", REMOTE_CONSOLE: "Remote console (WebAuthn)", TERMINAL: "終端機 Terminal",
  RECOVERY: "復原頁 Recovery page", NO_PAGE: "-",
};
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** The control token must never leave this computer. */
export function assertLocalhost(url: string): void {
  const parsed = new URL(url);
  const local = parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
  if (!local || parsed.protocol !== "http:" || parsed.username) {
    throw new Error("PADOS API must be localhost");
  }
}

const record = (value: unknown): Record<string, unknown> => (typeof value === "object" && value !== null ? (value as Record<string, unknown>) : {});
const text = (value: unknown): string => (typeof value === "string" ? value : "");
const count = (value: unknown): number => (typeof value === "number" ? value : 0);
const list = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? value.map(record) : []);

/** The server's own code of a refusal (``pados.error.v1``), else the HTTP status. */
function refusal(status: number, body: Record<string, unknown>): string {
  return text(record(body.error).code) || text(body.detail) || `HTTP_${status}`;
}

export class PadosClient {
  constructor(private readonly baseUrl: string, private readonly token: string) {}

  private async call(path: string, body?: unknown): Promise<Record<string, unknown>> {
    assertLocalhost(this.baseUrl);
    const answer = await requestUrl({
      url: `${this.baseUrl}${path}`, method: body === undefined ? "GET" : "POST", throw: false,
      headers: { "Content-Type": "application/json", ...(this.token ? { "X-PADOS-Control-Token": this.token } : {}) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    let parsed: Record<string, unknown> = {};
    try { parsed = record(JSON.parse(answer.text)); } catch { parsed = {}; }
    if (answer.status < 200 || answer.status > 299) throw new Error(refusal(answer.status, parsed));
    return parsed;
  }

  async health(): Promise<boolean> { return (await this.call("/control/health")).localhost_only === true; }

  async projects(): Promise<Project[]> {
    return list((await this.call("/control/projects")).projects).map((row) => ({ id: text(row.id), name: text(row.name) })).filter((row) => UUID.test(row.id));
  }

  async vault(projectId: string): Promise<VaultState> {
    const found = record((await this.call(`/control/projects/${encodeURIComponent(projectId)}/vault`)).vault);
    return { state: text(found.state), vault: text(found.vault) || null, setting: text(found.setting) };
  }

  async exportNotes(projectId: string): Promise<ExportReport> {
    const made = record((await this.call(`/control/projects/${encodeURIComponent(projectId)}/vault/export`, {})).export);
    return { folder: text(made.folder), written: count(made.written), unchanged: count(made.unchanged), removed: count(made.removed),
      skipped: list(made.skipped).map((row) => ({ path: text(row.path), reason: text(row.reason) })) };
  }

  async decisions(): Promise<Decision[]> {
    return list((await this.call("/control/decisions")).items).map((row) => ({ id: text(row.id), title: text(row.title), kind: text(row.kind), where: text(row.where),
      project_name: text(row.project_name) || null, commands: Array.isArray(row.commands) ? row.commands.map(text).filter(Boolean) : [] }));
  }

  async submitWork(projectId: string, title: string, body: string, key: string): Promise<string> {
    return text(record((await this.call("/control/work-requests", { project_id: projectId, title, body, idempotency_key: key })).work_request).id);
  }
}

/** A form of one question or two; resolves ``null`` when it is closed without an answer. */
class AskModal extends Modal {
  private answer: string[] | null = null;
  constructor(app: App, private readonly title: string, private readonly fields: { label: string; long?: boolean; hidden?: boolean }[], private readonly action: string, private readonly done: (answer: string[] | null) => void) { super(app); }

  onOpen(): void {
    this.titleEl.textContent = this.title;
    const form = this.contentEl.createEl("form", { cls: "pados-form" });
    const inputs = this.fields.map((field) => {
      const label = form.createEl("label", { text: field.label });
      if (field.long) return label.createEl("textarea", { attr: { rows: "6" } });
      return label.createEl("input", { cls: field.hidden ? "pados-hidden-text" : "", attr: { type: "text", autocomplete: "off", spellcheck: "false" } });
    });
    form.createEl("button", { text: this.action, attr: { type: "submit" } });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const values = inputs.map((input) => input.value.trim());
      if (values.some((value) => !value)) return;
      this.answer = values;
      this.close();
    });
  }

  onClose(): void { this.contentEl.empty(); this.done(this.answer); }
}

class ChooseModal extends Modal {
  private chosen: Project | null = null;
  constructor(app: App, private readonly projects: Project[], private readonly done: (project: Project | null) => void) { super(app); }

  onOpen(): void {
    this.titleEl.textContent = "PADOS 專案 Project";
    for (const project of this.projects) {
      this.contentEl.createEl("button", { text: project.name, cls: "pados-choice" }).addEventListener("click", () => { this.chosen = project; this.close(); });
    }
  }

  onClose(): void { this.contentEl.empty(); this.done(this.chosen); }
}

class DecisionsModal extends Modal {
  constructor(app: App, private readonly items: Decision[]) { super(app); }

  onOpen(): void {
    this.titleEl.textContent = `PADOS 待決定 Open decisions (${this.items.length})`;
    if (!this.items.length) this.contentEl.createEl("p", { text: "沒有等待決定的項目。 Nothing waits for a decision." });
    for (const item of this.items) this.show(this.contentEl, item);
  }

  private show(parent: ObsidianElement, item: Decision): void {
    const row = parent.createEl("div", { cls: "pados-decision" });
    row.createEl("strong", { text: item.title });
    row.createEl("div", { text: [item.project_name, item.kind].filter(Boolean).join(" · ") });
    row.createEl("div", { text: `在哪裡決定 Decided in: ${WHERE[item.where] ?? item.where}` });
    for (const command of item.commands) row.createEl("code", { text: command });
  }

  onClose(): void { this.contentEl.empty(); }
}

export class PadosControlSurfacePlugin extends Plugin {
  settings: PadosSettings = DEFAULT_SETTINGS;
  status = "offline";
  private token = "";
  private pending: { content: string; key: string } | null = null;

  async onload(): Promise<void> {
    const saved = record(await this.loadData());
    this.settings = { apiBaseUrl: text(saved.apiBaseUrl) || DEFAULT_SETTINGS.apiBaseUrl, projectId: UUID.test(text(saved.projectId)) ? text(saved.projectId) : "" };
    this.addRibbonIcon("blocks", "PADOS: 更新筆記 Refresh notes", () => { void this.run(() => this.refresh()); });
    const commands: [string, string, () => Promise<void>][] = [
      ["pados-refresh-projections", "更新專案筆記 Refresh project notes", () => this.refresh()],
      ["pados-open-decisions", "列出待決定項目 List open decisions", () => this.decisions()],
      ["pados-work-request", "提出工作請求 Submit a work request", () => this.submitWork()],
      ["pados-choose-project", "選擇專案 Choose the project", async () => { await this.project(true); }],
      ["pados-forget-token", "忘記 control token Forget the control token", async () => { this.token = ""; new Notice("PADOS: control token 已清除 forgotten"); }],
    ];
    for (const [id, name, action] of commands) this.addCommand({ id, name, callback: () => { void this.run(action); } });
    this.registerMarkdownCodeBlockProcessor("pados-control", (_source, element) => {
      element.textContent = "PADOS …";
      void this.check().then(() => { element.textContent = `PADOS ${this.status}`; });
    });
  }

  onunload(): void { this.token = ""; }

  /** Every failure is shown with the server's code; a refused token is asked for again the next time. */
  async run(action: () => Promise<void>): Promise<void> {
    try { await action(); } catch (error: unknown) {
      const message = error instanceof Error ? error.message : "UNKNOWN";
      if (/^(FORBIDDEN|UNAUTHORIZED|HTTP_40[13])$|control token/i.test(message)) this.token = "";
      new Notice(`PADOS: ${message}`, 10_000);
    }
  }

  async check(): Promise<void> {
    try { this.status = (await new PadosClient(this.settings.apiBaseUrl, "").health()) ? "online" : "offline"; } catch { this.status = "offline"; }
  }

  private ask(title: string, fields: { label: string; long?: boolean; hidden?: boolean }[], action: string): Promise<string[] | null> {
    return new Promise((resolve) => { new AskModal(this.app, title, fields, action, resolve).open(); });
  }

  private async client(): Promise<PadosClient | null> {
    assertLocalhost(this.settings.apiBaseUrl);
    if (!this.token) {
      const answer = await this.ask("PADOS control token", [{ label: "只保留在記憶體，關閉 Obsidian 後清除。 Kept in memory only, until Obsidian closes.", hidden: true }], "使用 Use");
      if (!answer) return null;
      this.token = answer[0];
    }
    return new PadosClient(this.settings.apiBaseUrl, this.token);
  }

  private async project(again = false): Promise<{ client: PadosClient; projectId: string } | null> {
    const client = await this.client();
    if (!client) return null;
    if (this.settings.projectId && !again) return { client, projectId: this.settings.projectId };
    const projects = await client.projects();
    const chosen = await new Promise<Project | null>((resolve) => { new ChooseModal(this.app, projects, resolve).open(); });
    if (!chosen) return null;
    this.settings = { ...this.settings, projectId: chosen.id };
    await this.saveData(this.settings);
    return { client, projectId: chosen.id };
  }

  /** PADOS writes the notes itself, into the vault its operator configured; this vault must be that one. */
  async refresh(): Promise<void> {
    const found = await this.project();
    if (!found) return;
    const vault = await found.client.vault(found.projectId);
    if (vault.state !== "READY") throw new Error(`${vault.state} (${vault.setting})`);
    if (vault.vault !== this.app.vault.getName()) throw new Error(`PADOS 設定的是另一個 vault PADOS is set to another vault: ${vault.vault ?? "-"} (${vault.setting})`);
    const report = await found.client.exportNotes(found.projectId);
    const skipped = report.skipped.map((item) => `\n${item.path}: ${item.reason}`).join("");
    new Notice(`PADOS: ${report.folder}\n寫入 written ${report.written}, 未變 unchanged ${report.unchanged}, 移除 removed ${report.removed}${skipped}`, 10_000);
  }

  async decisions(): Promise<void> {
    const client = await this.client();
    if (client) new DecisionsModal(this.app, await client.decisions()).open();
  }

  async submitWork(): Promise<void> {
    const found = await this.project();
    if (!found) return;
    const answer = await this.ask("PADOS 工作請求 Work request", [{ label: "標題 Title" }, { label: "內容 Text", long: true }], "送出 Submit");
    if (!answer) return;
    const content = JSON.stringify([found.projectId, ...answer]);
    // The same words sent again after a lost reply keep their key, so PADOS records them once.
    if (this.pending?.content !== content) this.pending = { content, key: `obsidian-${globalThis.crypto.randomUUID()}` };
    const id = await found.client.submitWork(found.projectId, answer[0], answer[1], this.pending.key);
    this.pending = null;
    new Notice(`PADOS: 工作請求已建立，仍需核准。 Work request created; it still needs approval.\n${id}`, 10_000);
  }
}

export default PadosControlSurfacePlugin;
