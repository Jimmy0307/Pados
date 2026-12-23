// The built file, loaded the way Obsidian loads it, against a stand-in for Obsidian and for the PADOS API.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import { beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const stub = fileURLToPath(new URL("./obsidian-stub.cjs", import.meta.url));
const resolve = Module._resolveFilename;
Module._resolveFilename = (name, ...rest) => (name === "obsidian" ? stub : resolve(name, ...rest));
const { world } = require(stub);
// Obsidian evaluates main.js as CommonJS, whatever package.json says.
const built = new Module("main.cjs");
built.filename = fileURLToPath(new URL("../dist/main.js", import.meta.url));
built.paths = [];
built._compile(readFileSync(built.filename, "utf8"), "main.cjs");
const { default: Pados, assertLocalhost } = built.exports;

const PROJECT = "325f8168-efec-4818-99ac-b00a03d6accd";
const TOKEN = "synthetic-control-value";
const reply = (status, body) => ({ status, text: JSON.stringify(body) });
const answers = (table) => async ({ url }) => { const path = new URL(url).pathname; return table[path] ?? reply(404, { detail: "NOT_FOUND" }); };
const fill = (modal, ...values) => { const form = modal.contentEl.all("form")[0]; [...form.all("input"), ...form.all("textarea")].forEach((input, at) => { input.value = values[at]; }); form.fire("submit"); };

async function plugin(data = null) {
  const made = new Pados({ vault: { getName: () => "筆記" } });
  made.data = data;
  await made.onload();
  return made;
}

/** Answers each dialog: the token, the project, then the given form. */
const person = (...form) => { world.onModal = (modal) => {
  if (modal.titleEl.textContent === "PADOS control token") fill(modal, TOKEN);
  else if (modal.titleEl.textContent.startsWith("PADOS 專案")) modal.contentEl.all("button")[0].fire("click");
  else if (modal.titleEl.textContent.startsWith("PADOS 工作請求")) fill(modal, ...form);
}; };

beforeEach(() => { Object.assign(world, { notices: [], modals: [], requests: [], onModal: () => {} }); });

test("only this computer is ever called", async () => {
  for (const url of ["http://example.org", "https://127.0.0.1.example.org", "http://user@127.0.0.1:8088", "file:///x"]) assert.throws(() => assertLocalhost(url), /localhost/);
  assertLocalhost("http://127.0.0.1:8088");
  const made = await plugin({ apiBaseUrl: "http://example.org", projectId: PROJECT });
  person();
  await made.run(() => made.refresh());
  assert.equal(world.requests.length, 0);
  assert.match(world.notices[0], /must be localhost/);
});

test("refresh asks PADOS to write the notes, and keeps the token out of the data file", async () => {
  const made = await plugin();
  person();
  world.respond = answers({ "/control/projects": reply(200, { projects: [{ id: PROJECT, name: "示範" }] }),
    [`/control/projects/${PROJECT}/vault`]: reply(200, { vault: { state: "READY", vault: "筆記", setting: "PADOS_OBSIDIAN_VAULT" } }),
    [`/control/projects/${PROJECT}/vault/export`]: reply(200, { export: { folder: "PADOS/示範", written: 2, unchanged: 1, removed: 0, skipped: [{ path: "a.md", reason: "EDITED" }] } }) });
  await made.run(() => made.refresh());
  assert.deepEqual(world.requests.map((item) => item.method), ["GET", "GET", "POST"]);
  assert.ok(world.requests.every((item) => item.headers["X-PADOS-Control-Token"] === TOKEN));
  assert.match(world.notices[0], /written 2.*\na\.md: EDITED/s);
  assert.deepEqual(made.data, { apiBaseUrl: "http://127.0.0.1:8088", projectId: PROJECT });
  assert.ok(!JSON.stringify([made.data, world.notices]).includes(TOKEN));
});

test("another vault than the configured one is not written", async () => {
  const made = await plugin({ projectId: PROJECT });
  person();
  world.respond = answers({ [`/control/projects/${PROJECT}/vault`]: reply(200, { vault: { state: "READY", vault: "別的", setting: "PADOS_OBSIDIAN_VAULT" } }) });
  await made.run(() => made.refresh());
  assert.equal(world.requests.length, 1);
  assert.match(world.notices[0], /another vault: 別的/);
});

test("open decisions are listed with the place where they are decided, and nothing decides them here", async () => {
  const made = await plugin();
  person();
  world.respond = answers({ "/control/decisions": reply(200, { items: [{ id: "1", title: "<b>用哪個？</b>", kind: "PROJECT", where: "TERMINAL", project_name: "示範", commands: ["pados memory decision-answer"] }] }) });
  await made.run(() => made.decisions());
  const shown = world.modals.at(-1);
  assert.match(shown.contentEl.words, /<b>用哪個？<\/b>[\s\S]*Terminal[\s\S]*pados memory decision-answer/); // as text, not as HTML
  assert.equal(shown.contentEl.all("button").length, 0);
});

test("a work request that is sent again after a failure keeps its key", async () => {
  const made = await plugin({ projectId: PROJECT });
  person("整理連結", "請檢查文件");
  world.respond = async () => reply(503, { error: { code: "DATABASE_UNAVAILABLE" } });
  await made.run(() => made.submitWork());
  assert.match(world.notices[0], /DATABASE_UNAVAILABLE/);
  world.respond = answers({ "/control/work-requests": reply(200, { work_request: { id: "w-1" } }) });
  await made.run(() => made.submitWork());
  const sent = world.requests.map((item) => JSON.parse(item.body));
  assert.deepEqual([sent[0].project_id, sent[0].title, sent[0].body], [PROJECT, "整理連結", "請檢查文件"]);
  assert.equal(sent[0].idempotency_key, sent[1].idempotency_key);
  await made.run(() => made.submitWork());
  assert.notEqual(JSON.parse(world.requests[2].body).idempotency_key, sent[0].idempotency_key);
});

test("a refused token is asked for again, and closing the question sends nothing", async () => {
  const made = await plugin();
  person();
  world.respond = async () => reply(403, { error: { code: "FORBIDDEN" }, detail: "invalid control token" });
  await made.run(() => made.decisions());
  assert.match(world.notices[0], /FORBIDDEN/);
  world.onModal = (modal) => modal.close();
  await made.run(() => made.decisions());
  assert.equal(world.requests.length, 1);
});

test("the code block shows whether PADOS answers", async () => {
  const made = await plugin();
  const element = { textContent: "" };
  world.respond = answers({ "/control/health": reply(200, { localhost_only: true }) });
  made.blocks.get("pados-control")("", element);
  await new Promise((done) => setTimeout(done, 10));
  assert.equal(element.textContent, "PADOS online");
  assert.equal(world.requests[0].headers["X-PADOS-Control-Token"], undefined);
});
