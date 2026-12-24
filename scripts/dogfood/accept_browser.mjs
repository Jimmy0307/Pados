// SPDX-License-Identifier: AGPL-3.0-only
// One real browser for accept_e2e.py, with a SOFTWARE AUTHENTICATOR (Chromium's virtual one: it opens no prompt of the
// operating system and is no evidence for Windows Hello or a physical key). It stays open while the server restarts.
// One JSON command per line on stdin ({"do": "pair", ...}); one JSON answer per line on stdout.
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import readline from "node:readline";

const { chromium } = createRequire(new URL("../../web/package.json", import.meta.url))("@playwright/test");
const { PADOS_WALK_PORT: port, PADOS_WALK_OUT: out } = process.env;
const base = (host) => `http://${host}:${port}/ui/operator.html`;
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1366, height: 900 } });
const cdp = await page.context().newCDPSession(page);
await cdp.send("WebAuthn.enable");
await cdp.send("WebAuthn.addVirtualAuthenticator", { options: { protocol: "ctap2", transport: "internal", hasResidentKey: true,
  hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
const asked = [];
page.on("dialog", (dialog) => { asked.push(dialog.message()); void dialog.accept(); });
let shots = 0;
const shot = (name) => page.screenshot({ path: path.join(out, `${String(shots += 1).padStart(2, "0")}-${name}.png`), fullPage: true });

async function open(host, hash) {
  await page.goto("about:blank");
  await page.goto(`${base(host)}${hash}`);
  await page.locator("#control-nav [data-page]").first().waitFor({ state: "attached" });
}

const steps = {
  async pair({ host, code }) {
    await open(host, "#/identity");
    await page.locator("input[name=pairing-code]").fill(code);
    await page.locator("input[name=device-label]").fill("Accept E2E");
    await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
    await page.getByText("已配對為 Accept E2E").first().waitFor();
    const block = page.getByTestId("security-keys").getByTestId("key-blocked");
    await page.getByTestId("security-keys").getByText(/尚未註冊任何金鑰|可以使用/).first().waitFor();
    await shot(`paired-${host}`);
    return { block: await block.count() ? await block.getAttribute("data-block") : null, link: await block.count() ? await block.getByRole("link").getAttribute("href") : null };
  },
  async blocked() {
    await open("localhost", "#/decisions");
    const block = page.getByTestId("key-blocked");
    await block.waitFor();
    await shot("decision-without-a-key");
    return { block: await block.getAttribute("data-block") };
  },
  async register() {
    await open("localhost", "#/identity");
    const panel = page.getByTestId("security-keys");
    await panel.locator("input[name=key-label]").fill("Software authenticator");
    await panel.getByRole("button", { name: "註冊金鑰" }).click();
    await panel.getByTestId("key-code").waitFor();
    await shot("key-waits-for-the-terminal");
    const code = await panel.getByTestId("key-code").innerText();
    const listing = await page.evaluate(async () => (await fetch("/identity/v1/keys")).text());
    return { command: await panel.getByTestId("key-command").innerText(), code, listing_has_code: listing.includes(code) || !listing.includes("PENDING") };
  },
  async second() {
    // Another device: the first authenticator refuses a second key for the same person.
    const usb = await cdp.send("WebAuthn.addVirtualAuthenticator", { options: { protocol: "ctap2", transport: "usb", hasResidentKey: true,
      hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
    await open("localhost", "#/identity");
    const panel = page.getByTestId("security-keys");
    await panel.locator("input[name=key-label]").fill("Second software authenticator");
    await panel.getByRole("button", { name: "註冊金鑰" }).click();
    await panel.getByTestId("key-approval").waitFor();
    // Unplugged again: it would touch itself for the approval, and a browser ends the prompt when a wrong key is touched.
    await cdp.send("WebAuthn.removeVirtualAuthenticator", { authenticatorId: usb.authenticatorId });
    await shot("second-key-waits-for-the-first");
    return {};
  },
  async approve() {
    const answer = page.waitForResponse((response) => response.url().endsWith("/approval"));
    await page.getByTestId("key-approval").getByRole("button").click();
    const response = await answer;
    await page.getByTestId("key-approval").waitFor({ state: "detached", timeout: 15_000 });
    await shot("two-keys-ready");
    return { http: response.status(), asked: asked.at(-1) };
  },
  async revoke({ label }) {
    await open("localhost", "#/identity");
    const row = page.locator("[data-testid=security-key]").filter({ hasText: label });
    const answer = page.waitForResponse((response) => response.url().endsWith("/change"));
    await row.getByRole("button", { name: "撤銷" }).click();
    const response = await answer;
    await page.locator('[data-testid=security-key][data-status=REVOKED]').filter({ hasText: label }).waitFor({ timeout: 15_000 });
    await shot("second-key-revoked-with-the-first");
    return { http: response.status(), asked: asked.at(-1) };
  },
  async console({ port: listener }) {
    const response = await page.goto(`http://localhost:${listener}/ui/remote.html`);
    await page.locator("input[name=actor]").waitFor();
    await shot("remote-console-at-localhost");
    return { frame: response.headers()["x-frame-options"], address: (await response.serverAddr())?.ipAddress };
  },
  async ready() {
    await page.locator('[data-testid=security-key][data-status=ACTIVE]').waitFor({ timeout: 15_000 });
    await shot("key-ready");
    return {};
  },
  async accept() {
    await open("localhost", "#/decisions");
    const item = page.locator("[data-testid=decision][data-kind=RESULT]");
    await item.getByRole("button", { name: "用我的金鑰接受" }).waitFor();
    await shot("result-before-the-decision");
    const answer = page.waitForResponse((response) => response.url().endsWith("/decision"));
    await item.getByRole("button", { name: "用我的金鑰接受" }).click();
    const response = await answer;
    const body = await response.json();
    await item.waitFor({ state: "detached", timeout: 15_000 });
    await shot("result-accepted");
    return { http: response.status(), body, asked: asked.at(-1) };
  },
  async run({ project, loop }) {
    await open("localhost", `#/workloop?project=${project}&run=${loop}`);
    await page.getByText("已用您的安全金鑰接受").waitFor({ timeout: 15_000 });
    await shot("run-shows-acceptance");
    return {};
  },
};

for await (const line of readline.createInterface({ input: process.stdin })) {
  const command = JSON.parse(line);
  if (command.do === "stop") break;
  try {
    console.log(JSON.stringify({ ok: true, ...await steps[command.do](command) }));
  } catch (error) {
    await shot("failure").catch(() => undefined);
    console.log(JSON.stringify({ ok: false, error: String(error).slice(0, 600) }));
  }
}
await browser.close();
