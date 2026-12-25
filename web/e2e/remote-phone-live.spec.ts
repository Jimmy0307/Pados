// SPDX-License-Identifier: AGPL-3.0-only
// Unmocked: a real `pados serve` with the Remote surface on loopback. Two browsers: a phone of 390 px on the Remote console
// with Chromium's software authenticator, and a paired Control Center. Run by scripts/dogfood/remote_phone_e2e.py.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Browser, type Page } from "@playwright/test";

const seedFile = process.env.PADOS_E2E_PHONE_SEED;
const port = Number(process.env.PADOS_WEB_PORT || 5173);
// An installed PADOS (E2E_PROGRAM): the phone opens the console of `pados remote serve` on that port, the desk the Control Center itself.
const phoneUrl = `http://localhost:${port}/${process.env.E2E_PROGRAM ? "ui/remote.html" : ""}`;
const deskUrl = process.env.E2E_PROGRAM ? `${process.env.PADOS_WEB_BACKEND_URL}/ui` : `http://127.0.0.1:${port}`;
const TASK = "檢查手冊裡的連結";
const BROKEN = "# 使用指南\n\n更多內容見[安裝步驟](missing-install.md)。\n";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live remote spec`);
  return value;
}

const shot = (page: Page, name: string) => page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });
const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

async function phonePage(browser: Browser): Promise<Page> {
  const seed = JSON.parse(readFileSync(env("PADOS_E2E_PHONE_SEED"), "utf8")) as { actor: string; access: string; pkcs8: string; key_handle: string };
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  const { authenticatorId } = await cdp.send("WebAuthn.addVirtualAuthenticator", { options: {
    protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
  await cdp.send("WebAuthn.addCredential", { authenticatorId, credential: {
    credentialId: seed.key_handle, isResidentCredential: false, rpId: "localhost", privateKey: seed.pkcs8, signCount: 0 } });
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto(phoneUrl);
  await page.getByLabel("Actor（操作者）").fill(seed.actor);
  await page.getByLabel("Access proof（存取證明）").fill(seed.access);
  await page.getByLabel("確認 Home Base 來源").check();
  await page.getByRole("button", { name: "連線", exact: true }).click();
  await expect(page.getByRole("region", { name: "連線狀態" })).toContainText("Home Base");
  await expect(page.locator(".rc-tabs button").first()).toBeVisible();
  return page;
}

async function deskPage(browser: Browser): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto(`${deskUrl}/operator.html#/decisions`);
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill("Remote live desk");
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByText("已配對為 Remote live desk").first()).toBeVisible({ timeout: 20_000 });
  return page;
}

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "PADOS 頁面" }).getByRole("button", { name: new RegExp(`^${name}`) }).click();
const again = (page: Page) => page.getByRole("button", { name: "重新整理" }).click();

async function send(phone: Page, words: string): Promise<void> {
  await tab(phone, "任務");
  await phone.getByLabel("專案").selectOption({ label: "圖書館手冊" });
  await phone.getByLabel("要做什麼？").fill(words);
  await phone.getByRole("button", { name: "建立任務" }).click();
  await expect(phone.getByRole("status")).toContainText("在家中的電腦以草稿等待", { timeout: 20_000 });
}

/** The person at the home computer gives the task its kind of work and approves exactly that. */
async function complete(desk: Page, words: string): Promise<void> {
  await desk.goto(`${deskUrl}/operator.html#/decisions`);
  await desk.reload();
  await desk.getByTestId("decision").filter({ hasText: words }).getByRole("button", { name: "選擇工作類型" }).click();
  await expect(desk.getByTestId("remote-draft")).toContainText("這是草稿");
  await desk.getByRole("button", { name: "選擇工作類型" }).click();
  await desk.locator("select[name=work-kind]").selectOption("CHECK_LINKS");
  await desk.locator("form button[type=submit]").last().click();
  await expect(desk.getByTestId("work-plan")).toContainText("markdown_reference_check");
}

test.use({ actionTimeout: 30_000 });
test("live: a task from the phone is completed, approved, run and accepted; a stopped run is cancelled; the phone reconnects", async ({ browser }) => {
  test.skip(!seedFile, "run by scripts/dogfood/remote_phone_e2e.py --playwright");
  test.setTimeout(420_000);
  const phone = await phonePage(browser);
  await send(phone, TASK);
  await tab(phone, "心智圖");
  await expect(phone.locator(".rc-map-task")).toContainText("草稿");
  await expect(phone.locator(".rc-map-task")).toContainText("選擇工作類型");
  await fits(phone);
  await shot(phone, "01-phone-draft");

  const desk = await deskPage(browser);
  await shot(desk, "02-desk-decisions");
  await complete(desk, TASK);
  await shot(desk, "03-desk-approval");
  await again(phone);
  await expect(phone.locator(".rc-map-task")).toContainText("等待核准執行");
  await desk.getByRole("button", { name: "核准", exact: true }).click();
  await expect(desk.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "COMPLETED", { timeout: 90_000 });
  await desk.getByRole("button", { name: "提交候選結果" }).click();
  await expect(desk.getByTestId("candidate-waiting")).toBeVisible({ timeout: 30_000 });

  await again(phone);
  await expect(phone.locator(".rc-map-task")).toContainText("結果等待您決定");
  await phone.locator(".rc-map-origin").click();
  const detail = phone.getByRole("complementary", { name: "工作詳細資料" });
  await expect(detail).toContainText("圖書館手冊");
  await expect(detail).toContainText("成功");
  await shot(phone, "04-phone-result-waiting");
  await phone.keyboard.press("Escape");
  await tab(phone, "動作");
  await expect(phone.getByRole("region", { name: "動作" })).toContainText(TASK);
  await phone.getByRole("button", { name: "核准", exact: true }).click();
  await expect(phone.getByRole("status")).toContainText("核准：結果已接受並記錄。", { timeout: 30_000 });
  await tab(phone, "心智圖");
  await expect(phone.locator(".rc-map-task")).toContainText("結果已接受");
  await phone.locator(".rc-map-origin").click();
  await expect(detail).toContainText("收據");
  await fits(phone);
  await shot(phone, "05-phone-accepted");
  await phone.keyboard.press("Escape");

  // A second task finds a broken link and stops; the phone ends it.
  const broken = await desk.evaluate(async ([project, content, sha]) => {
    const session = await (await fetch("/identity/v1/session")).json() as { csrf_token: string };
    const answer = await fetch(`/control/projects/${project}/documents`, { method: "POST", headers: { "Content-Type": "application/json", "X-PADOS-CSRF": session.csrf_token },
      body: JSON.stringify({ path: "guide.md", content, replace: true, expected_sha256: sha, idempotency_key: "remote-live-broken-1" }) });
    return answer.status;
  }, [env("PADOS_E2E_PROJECT_ID"), BROKEN, env("PADOS_E2E_GUIDE_SHA")]);
  expect(broken).toBe(200);
  await send(phone, "再檢查一次");
  await complete(desk, "再檢查一次");
  await desk.getByRole("button", { name: "核准", exact: true }).click();
  await expect(desk.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "WAITING_HUMAN", { timeout: 90_000 });

  await phone.context().setOffline(true);
  await expect(phone.getByRole("region", { name: "連線狀態" })).toContainText("已斷線");
  await tab(phone, "執行");
  await phone.context().setOffline(false);
  const stopped = phone.locator(".rc-run.rc-stopped");
  await expect(stopped).toContainText("再檢查一次", { timeout: 20_000 });
  await expect(stopped.getByRole("button", { name: /暫停/ })).toHaveCount(0);
  await shot(phone, "06-phone-stopped-after-reconnect");
  await stopped.getByRole("button", { name: /取消/ }).click();
  await expect(phone.getByRole("status")).toContainText("執行已取消");
  await expect(phone.locator(".rc-run.rc-cancelled")).toContainText("再檢查一次");
  await fits(phone);
  await shot(phone, "07-phone-cancelled");
  await tab(phone, "專案");
  await expect(phone.getByRole("region", { name: "專案" })).not.toContainText("花園手冊");
  const stored = await phone.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  expect(stored).not.toContain(TASK);
});
