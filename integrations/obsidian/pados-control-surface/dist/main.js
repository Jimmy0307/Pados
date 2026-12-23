"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.PadosControlSurfacePlugin = exports.PadosClient = void 0;
exports.assertLocalhost = assertLocalhost;
// SPDX-License-Identifier: AGPL-3.0-only
// PADOS in Obsidian. The plugin has no authority of its own: it calls the control API of the PADOS on this computer, which
// decides. It can ask PADOS to refresh the project's notes, list what waits for a decision, and submit a work request.
// It decides nothing: a decision is made where PADOS says it is made.
//
// The control token is typed by the person, kept in memory until Obsidian closes, and sent to this computer only. It is
// never written to a note, to the plugin's data file or to a log. Requests go through Obsidian's requestUrl, because PADOS
// does not accept calls from other web origins and Obsidian's window is one.
const obsidian_1 = require("obsidian");
const DEFAULT_SETTINGS = { apiBaseUrl: "http://127.0.0.1:8088", projectId: "" };
const WHERE = {
    CONTROL_CENTER: "PADOS 控制中心 Control Center", REMOTE_CONSOLE: "Remote console (WebAuthn)", TERMINAL: "終端機 Terminal",
    RECOVERY: "復原頁 Recovery page", NO_PAGE: "-",
};
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
/** The control token must never leave this computer. */
function assertLocalhost(url) {
    const parsed = new URL(url);
    const local = parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
    if (!local || parsed.protocol !== "http:" || parsed.username) {
        throw new Error("PADOS API must be localhost");
    }
}
const record = (value) => (typeof value === "object" && value !== null ? value : {});
const text = (value) => (typeof value === "string" ? value : "");
const count = (value) => (typeof value === "number" ? value : 0);
const list = (value) => (Array.isArray(value) ? value.map(record) : []);
/** The server's own code of a refusal (``pados.error.v1``), else the HTTP status. */
function refusal(status, body) {
    return text(record(body.error).code) || text(body.detail) || `HTTP_${status}`;
}
class PadosClient {
    baseUrl;
    token;
    constructor(baseUrl, token) {
        this.baseUrl = baseUrl;
        this.token = token;
    }
    async call(path, body) {
        assertLocalhost(this.baseUrl);
        const answer = await (0, obsidian_1.requestUrl)({
            url: `${this.baseUrl}${path}`, method: body === undefined ? "GET" : "POST", throw: false,
            headers: { "Content-Type": "application/json", ...(this.token ? { "X-PADOS-Control-Token": this.token } : {}) },
            ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        });
        let parsed = {};
        try {
            parsed = record(JSON.parse(answer.text));
        }
        catch {
            parsed = {};
        }
        if (answer.status < 200 || answer.status > 299)
            throw new Error(refusal(answer.status, parsed));
        return parsed;
    }
    async health() { return (await this.call("/control/health")).localhost_only === true; }
    async projects() {
        return list((await this.call("/control/projects")).projects).map((row) => ({ id: text(row.id), name: text(row.name) })).filter((row) => UUID.test(row.id));
    }
    async vault(projectId) {
        const found = record((await this.call(`/control/projects/${encodeURIComponent(projectId)}/vault`)).vault);
        return { state: text(found.state), vault: text(found.vault) || null, setting: text(found.setting) };
    }
    async exportNotes(projectId) {
        const made = record((await this.call(`/control/projects/${encodeURIComponent(projectId)}/vault/export`, {})).export);
        return { folder: text(made.folder), written: count(made.written), unchanged: count(made.unchanged), removed: count(made.removed),
            skipped: list(made.skipped).map((row) => ({ path: text(row.path), reason: text(row.reason) })) };
    }
    async decisions() {
        return list((await this.call("/control/decisions")).items).map((row) => ({ id: text(row.id), title: text(row.title), kind: text(row.kind), where: text(row.where),
            project_name: text(row.project_name) || null, commands: Array.isArray(row.commands) ? row.commands.map(text).filter(Boolean) : [] }));
    }
    async submitWork(projectId, title, body, key) {
        return text(record((await this.call("/control/work-requests", { project_id: projectId, title, body, idempotency_key: key })).work_request).id);
    }
}
exports.PadosClient = PadosClient;
/** A form of one question or two; resolves ``null`` when it is closed without an answer. */
class AskModal extends obsidian_1.Modal {
    title;
    fields;
    action;
    done;
    answer = null;
    constructor(app, title, fields, action, done) {
        super(app);
        this.title = title;
        this.fields = fields;
        this.action = action;
        this.done = done;
    }
    onOpen() {
        this.titleEl.textContent = this.title;
        const form = this.contentEl.createEl("form", { cls: "pados-form" });
        const inputs = this.fields.map((field) => {
            const label = form.createEl("label", { text: field.label });
            if (field.long)
                return label.createEl("textarea", { attr: { rows: "6" } });
            return label.createEl("input", { cls: field.hidden ? "pados-hidden-text" : "", attr: { type: "text", autocomplete: "off", spellcheck: "false" } });
        });
        form.createEl("button", { text: this.action, attr: { type: "submit" } });
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            const values = inputs.map((input) => input.value.trim());
            if (values.some((value) => !value))
                return;
            this.answer = values;
            this.close();
        });
    }
    onClose() { this.contentEl.empty(); this.done(this.answer); }
}
class ChooseModal extends obsidian_1.Modal {
    projects;
    done;
    chosen = null;
    constructor(app, projects, done) {
        super(app);
        this.projects = projects;
        this.done = done;
    }
    onOpen() {
        this.titleEl.textContent = "PADOS 專案 Project";
        for (const project of this.projects) {
            this.contentEl.createEl("button", { text: project.name, cls: "pados-choice" }).addEventListener("click", () => { this.chosen = project; this.close(); });
        }
    }
    onClose() { this.contentEl.empty(); this.done(this.chosen); }
}
class DecisionsModal extends obsidian_1.Modal {
    items;
    constructor(app, items) {
        super(app);
        this.items = items;
    }
    onOpen() {
        this.titleEl.textContent = `PADOS 待決定 Open decisions (${this.items.length})`;
        if (!this.items.length)
            this.contentEl.createEl("p", { text: "沒有等待決定的項目。 Nothing waits for a decision." });
        for (const item of this.items)
            this.show(this.contentEl, item);
    }
    show(parent, item) {
        const row = parent.createEl("div", { cls: "pados-decision" });
        row.createEl("strong", { text: item.title });
        row.createEl("div", { text: [item.project_name, item.kind].filter(Boolean).join(" · ") });
        row.createEl("div", { text: `在哪裡決定 Decided in: ${WHERE[item.where] ?? item.where}` });
        for (const command of item.commands)
            row.createEl("code", { text: command });
    }
    onClose() { this.contentEl.empty(); }
}
class PadosControlSurfacePlugin extends obsidian_1.Plugin {
    settings = DEFAULT_SETTINGS;
    status = "offline";
    token = "";
    pending = null;
    async onload() {
        const saved = record(await this.loadData());
        this.settings = { apiBaseUrl: text(saved.apiBaseUrl) || DEFAULT_SETTINGS.apiBaseUrl, projectId: UUID.test(text(saved.projectId)) ? text(saved.projectId) : "" };
        this.addRibbonIcon("blocks", "PADOS: 更新筆記 Refresh notes", () => { void this.run(() => this.refresh()); });
        const commands = [
            ["pados-refresh-projections", "更新專案筆記 Refresh project notes", () => this.refresh()],
            ["pados-open-decisions", "列出待決定項目 List open decisions", () => this.decisions()],
            ["pados-work-request", "提出工作請求 Submit a work request", () => this.submitWork()],
            ["pados-choose-project", "選擇專案 Choose the project", async () => { await this.project(true); }],
            ["pados-forget-token", "忘記 control token Forget the control token", async () => { this.token = ""; new obsidian_1.Notice("PADOS: control token 已清除 forgotten"); }],
        ];
        for (const [id, name, action] of commands)
            this.addCommand({ id, name, callback: () => { void this.run(action); } });
        this.registerMarkdownCodeBlockProcessor("pados-control", (_source, element) => {
            element.textContent = "PADOS …";
            void this.check().then(() => { element.textContent = `PADOS ${this.status}`; });
        });
    }
    onunload() { this.token = ""; }
    /** Every failure is shown with the server's code; a refused token is asked for again the next time. */
    async run(action) {
        try {
            await action();
        }
        catch (error) {
            const message = error instanceof Error ? error.message : "UNKNOWN";
            if (/^(FORBIDDEN|UNAUTHORIZED|HTTP_40[13])$|control token/i.test(message))
                this.token = "";
            new obsidian_1.Notice(`PADOS: ${message}`, 10_000);
        }
    }
    async check() {
        try {
            this.status = (await new PadosClient(this.settings.apiBaseUrl, "").health()) ? "online" : "offline";
        }
        catch {
            this.status = "offline";
        }
    }
    ask(title, fields, action) {
        return new Promise((resolve) => { new AskModal(this.app, title, fields, action, resolve).open(); });
    }
    async client() {
        assertLocalhost(this.settings.apiBaseUrl);
        if (!this.token) {
            const answer = await this.ask("PADOS control token", [{ label: "只保留在記憶體，關閉 Obsidian 後清除。 Kept in memory only, until Obsidian closes.", hidden: true }], "使用 Use");
            if (!answer)
                return null;
            this.token = answer[0];
        }
        return new PadosClient(this.settings.apiBaseUrl, this.token);
    }
    async project(again = false) {
        const client = await this.client();
        if (!client)
            return null;
        if (this.settings.projectId && !again)
            return { client, projectId: this.settings.projectId };
        const projects = await client.projects();
        const chosen = await new Promise((resolve) => { new ChooseModal(this.app, projects, resolve).open(); });
        if (!chosen)
            return null;
        this.settings = { ...this.settings, projectId: chosen.id };
        await this.saveData(this.settings);
        return { client, projectId: chosen.id };
    }
    /** PADOS writes the notes itself, into the vault its operator configured; this vault must be that one. */
    async refresh() {
        const found = await this.project();
        if (!found)
            return;
        const vault = await found.client.vault(found.projectId);
        if (vault.state !== "READY")
            throw new Error(`${vault.state} (${vault.setting})`);
        if (vault.vault !== this.app.vault.getName())
            throw new Error(`PADOS 設定的是另一個 vault PADOS is set to another vault: ${vault.vault ?? "-"} (${vault.setting})`);
        const report = await found.client.exportNotes(found.projectId);
        const skipped = report.skipped.map((item) => `\n${item.path}: ${item.reason}`).join("");
        new obsidian_1.Notice(`PADOS: ${report.folder}\n寫入 written ${report.written}, 未變 unchanged ${report.unchanged}, 移除 removed ${report.removed}${skipped}`, 10_000);
    }
    async decisions() {
        const client = await this.client();
        if (client)
            new DecisionsModal(this.app, await client.decisions()).open();
    }
    async submitWork() {
        const found = await this.project();
        if (!found)
            return;
        const answer = await this.ask("PADOS 工作請求 Work request", [{ label: "標題 Title" }, { label: "內容 Text", long: true }], "送出 Submit");
        if (!answer)
            return;
        const content = JSON.stringify([found.projectId, ...answer]);
        // The same words sent again after a lost reply keep their key, so PADOS records them once.
        if (this.pending?.content !== content)
            this.pending = { content, key: `obsidian-${globalThis.crypto.randomUUID()}` };
        const id = await found.client.submitWork(found.projectId, answer[0], answer[1], this.pending.key);
        this.pending = null;
        new obsidian_1.Notice(`PADOS: 工作請求已建立，仍需核准。 Work request created; it still needs approval.\n${id}`, 10_000);
    }
}
exports.PadosControlSurfacePlugin = PadosControlSurfacePlugin;
exports.default = PadosControlSurfacePlugin;
