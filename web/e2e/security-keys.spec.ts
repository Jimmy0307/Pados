// SPDX-License-Identifier: AGPL-3.0-only
// Mocked API with Chromium's software authenticator: registering a key, its confirmation, and a decision with it.
import axe from "axe-core";
import { expect, test, type Page } from "@playwright/test";
import { openPage } from "./navigation";
import { keyList, mockShell, projectId } from "./shell-fixture";
import { addVirtualKey } from "./virtual-key";

const local = `http://localhost:${Number(process.env.PADOS_WEB_PORT || 5173)}/operator.html`;
const digest = "ab".repeat(32);
const waitingKey = { key_id: "key_0123456789abcdef", label: "Laptop", status: "PENDING", synced: false, registered_at: "2026-12-24T00:00:00Z", confirmed_at: null, revoked_at: null,
  registered_here: true, expires_at: "2026-12-24T00:10:00Z", check_code: "ABCD-2345", confirm_command: "pados key confirm key_0123456789abcdef" };
const activeKey = { ...waitingKey, status: "ACTIVE", registered_here: undefined, check_code: undefined, confirm_command: undefined };
const result = { id: "approval:r", kind: "RESULT", where: "SECURITY_KEY", project_id: projectId, project_name: "Synthetic", goal_id: null, approval_id: "r", title: "Check the links",
  created_at: "2026-12-24T00:00:00Z", evidence: { candidate_id: "candidate:one", candidate_digest: digest, verification_status: "PASSED", loop_id: "l" } };
const options = { challenge: "AAECAwQFBgcICQoLDA0ODw", rp: { id: "localhost", name: "PADOS" }, user: { id: "b3duZXI", name: "owner", displayName: "owner" },
  pubKeyCredParams: [{ type: "public-key", alg: -7 }], timeout: 60_000, excludeCredentials: [] };

type Server = { keys: object[]; items: object[]; sent: { path: string; body: Record<string, unknown> }[] };

async function serve(page: Page, server: Server): Promise<void> {
  await mockShell(page);
  await page.route(/\/control\/decisions(\?.*)?$/, (route) => route.fulfill({ json: { status: "ok", items: server.items, truncated: false } }));
  await page.route("**/identity/v1/keys", (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: keyList(server.keys) });
    server.sent.push({ path: "register", body: route.request().postDataJSON() as Record<string, unknown> });
    server.keys = [waitingKey];
    return route.fulfill({ json: { key: waitingKey } });
  });
  await page.route("**/identity/v1/keys/registration-options", (route) => route.fulfill({ json: { public_key: options } }));
  await page.route("**/identity/v1/keys/*/revoke", (route) => route.fulfill({ status: 409, json: { detail: "KEY_LAST_ACTIVE" } }));
}

test("a new key shows the command and the code, and becomes ready by itself after the terminal", async ({ page }) => {
  await addVirtualKey(page);
  const server: Server = { keys: [], items: [], sent: [] };
  await serve(page, server);
  await page.goto(local);
  await page.locator('[data-step="key"]').getByRole("link").click();
  const panel = page.getByTestId("security-keys");
  await panel.locator("input[name=key-label]").fill("Laptop");
  await panel.getByRole("button", { name: "註冊金鑰" }).click();
  await expect(panel.getByTestId("key-command")).toHaveText("pados key confirm key_0123456789abcdef");
  await expect(panel.getByTestId("key-code")).toHaveText("ABCD-2345");
  expect(server.sent[0].body).toMatchObject({ label: "Laptop", challenge: options.challenge });
  expect((server.sent[0].body.registration as Record<string, string>).attestation_object.length).toBeGreaterThan(100);
  await page.evaluate(axe.source);
  const found = await page.evaluate(async () => (await (window as unknown as { axe: { run: (node: string) => Promise<{ violations: { id: string }[] }> } }).axe.run("[data-testid=security-keys]")).violations.map((item) => item.id));
  expect(found).toEqual([]);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  server.keys = [activeKey];  // `pados key confirm` in the terminal
  await expect(panel.getByTestId("security-key")).toHaveAttribute("data-status", "ACTIVE", { timeout: 8_000 });
  page.once("dialog", (dialog) => void dialog.accept());
  await panel.getByRole("button", { name: "撤銷" }).click();
  await expect(panel.getByRole("alert")).toContainText("這是您的最後一把金鑰");
});

test("127.0.0.1 says why a key needs localhost and links to the same page there", async ({ page }) => {
  await serve(page, { keys: [activeKey], items: [result], sent: [] });
  await page.goto("/operator.html");
  await openPage(page, "decisions");
  const blocked = page.getByTestId("key-blocked");
  await expect(blocked).toHaveAttribute("data-block", "LOCALHOST");
  await expect(blocked.getByRole("link")).toHaveAttribute("href", `${local}#/decisions`);
  await openPage(page, "identity");
  await expect(page.getByTestId("security-keys").getByRole("button", { name: "註冊金鑰" })).toHaveCount(0);
});

test("without a key the decision leads to its registration", async ({ page }) => {
  await serve(page, { keys: [], items: [result], sent: [] });
  await page.goto(`${local}#/decisions`);
  await expect(page.getByTestId("key-blocked")).toHaveAttribute("data-block", "NO_KEY");
  await page.getByTestId("key-blocked").getByRole("link").click();
  await expect(page.getByTestId("security-keys")).toBeVisible();
});

test("a decision signs exactly the shown content, and a changed result is not signed", async ({ page }) => {
  const key = await addVirtualKey(page);
  const server: Server = { keys: [activeKey], items: [result], sent: [] };
  await serve(page, server);
  await page.goto(`${local}#/decisions`);
  const made = await page.evaluate(async (challenge) => {
    const created = await navigator.credentials.create({ publicKey: { challenge: new TextEncoder().encode(challenge), rp: { id: "localhost", name: "PADOS" },
      user: { id: new Uint8Array([1]), name: "owner", displayName: "owner" }, pubKeyCredParams: [{ type: "public-key", alg: -7 }], authenticatorSelection: { userVerification: "required" } } }) as PublicKeyCredential;
    return created.id;
  }, options.challenge);
  let digestOfServer = "cd".repeat(32);
  await page.route("**/identity/v1/results/*/challenge", (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    server.sent.push({ path: "challenge", body });
    return route.fulfill({ json: { challenge_id: "00000000-0000-4000-8000-000000000001", expires_at: "", binding_digest: "", binding: { action: body.action, candidate_id: "candidate:one", candidate_digest: digestOfServer },
      public_key: { challenge: options.challenge, rpId: "localhost", timeout: 60_000, userVerification: "required", allowCredentials: [{ type: "public-key", id: made }] } } });
  });
  await page.route("**/identity/v1/results/*/decision", (route) => {
    server.sent.push({ path: "decision", body: route.request().postDataJSON() as Record<string, unknown> });
    server.items = [];
    return route.fulfill({ json: { outcome: "COMMITTED", candidate_id: "candidate:one", candidate_digest: digest } });
  });
  const asked: string[] = [];
  page.on("dialog", (dialog) => { asked.push(dialog.message()); void dialog.accept(); });
  const accept = page.getByRole("button", { name: "用我的金鑰接受" });
  await accept.click();
  await expect(page.getByRole("alert")).toContainText("目前的結果和這一頁顯示的不同");
  expect(asked[0]).toContain(digest.slice(0, 16));
  expect(server.sent.map((item) => item.path)).toEqual(["challenge"]);
  digestOfServer = digest;
  await accept.click();
  await expect(page.getByTestId("decision")).toHaveCount(0);
  expect(server.sent[2]).toMatchObject({ path: "decision", body: { action: "APPROVE", candidate_digest: digest, challenge_id: "00000000-0000-4000-8000-000000000001" } });
  const { credentials: kept } = await key.cdp.send("WebAuthn.getCredentials", { authenticatorId: key.id });
  expect(kept).toHaveLength(1);
});
