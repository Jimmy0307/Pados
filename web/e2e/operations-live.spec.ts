import { test, expect, type Page, type Request } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Unmocked: a real `pados serve`, its PostgreSQL and the Vite proxy, prepared by scripts/dogfood/operations_e2e.py (a
// project with evidence, two backups made in the terminal, one expired cache file). This spec pairs the browser, reads
// every section of 維運, checks a backup, filters the sign-in records and looks at the page on a phone. It deletes nothing.
const live = process.env.PADOS_E2E_OPERATIONS_LIVE === "1";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live operations spec`);
  return value;
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });
}

test.describe("live operations", () => {
  test.skip(!live, "set PADOS_E2E_OPERATIONS_LIVE=1 with a live pados serve (see scripts/dogfood/operations_e2e.py)");

  test("every section shows what the server measured, and a paired browser cannot delete", async ({ page }) => {
    test.setTimeout(180_000);
    const controlValue = readFileSync(env("PADOS_E2E_TOKEN_FILE"), "utf8").trim();
    const writes: Request[] = [];
    page.on("request", (request) => { if (request.method() !== "GET" && /\/control\//.test(request.url())) writes.push(request); });
    await page.goto("/operator.html");
    await page.getByRole("button", { name: "Control Center" }).click();
    await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "維運 (Operations)" }).click();
    await page.locator("input[name=pairing-code]").fill(mintPairingCode());
    await page.locator("input[name=device-label]").fill("Playwright operations");
    await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();

    await expect(page.getByTestId("ops-health").locator('.control-row [data-code="OK"]')).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId("ops-storage")).toContainText("維運示範");
    await expect(page.getByTestId("ops-logs")).toContainText("api");
    await expect(page.getByTestId("ops-metrics")).toContainText("/metrics");
    const cleanup = page.getByTestId("ops-cleanup");
    await expect(cleanup).toContainText("pados storage cleanup --confirm");
    await expect(cleanup.getByRole("button")).toHaveCount(0);

    const backups = page.getByTestId("ops-backups");
    await backups.getByRole("button", { name: "檢查 plain" }).click();
    await expect(backups).toContainText("所有檔案皆與校驗碼相符", { timeout: 60_000 });
    await backups.getByRole("button", { name: "檢查 sealed.padosbak" }).click();
    await expect(backups).toContainText("內容必須用通行密語才能檢查");

    const audit = page.getByTestId("ops-audit");
    await expect(audit.locator('[data-code="DEVICE_PAIRED"]').first()).toBeVisible();
    await audit.locator("select[name=audit-type]").selectOption("DEVICE_REVOKED");
    await expect(audit.locator("tbody tr")).toHaveCount(1);
    await shot(page, "01-operations-zh-tw");

    await page.getByRole("button", { name: "English", exact: true }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByRole("heading", { level: 1, name: "Operations" })).toBeVisible();
    const wide = await page.evaluate(() => [...document.querySelectorAll("body *")]
      .filter((node) => !node.closest("table") && node.scrollWidth > node.clientWidth && node.clientWidth > 0 && getComputedStyle(node).overflowX === "visible")
      .map((node) => `${node.tagName}.${node.className} ${node.scrollWidth}>${node.clientWidth} ${(node.textContent || "").slice(0, 60)}`));
    expect(wide).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await shot(page, "02-operations-en-390");

    expect(writes.map((request) => new URL(request.url()).pathname).every((path) => /\/backups\/[^/]+\/verify$/.test(path))).toBe(true);
    expect(await page.content()).not.toContain(controlValue);
  });
});
