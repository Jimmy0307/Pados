// SPDX-License-Identifier: AGPL-3.0-only
// For live specs that scripts/dogfood/flow_run.py starts: the environment it gives, and pairing with the code it made.
import { expect, type Page } from "@playwright/test";
import { join } from "node:path";

export const live = process.env.PADOS_E2E_FLOW_LIVE === "1";

export function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for a live spec`);
  return value;
}

export async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });
}

/** Opens the pages at the address of PADOS and pairs this browser, as a person does. */
export async function pairBrowser(page: Page, label: string): Promise<void> {
  await page.goto("operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await page.locator("input[name=pairing-code]").fill(env("PADOS_E2E_PAIRING_CODE"));
  await page.locator("input[name=device-label]").fill(label);
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByText(`已配對為 ${label}（裝置 dev_`).first()).toBeVisible({ timeout: 20_000 });
}

export async function fitsPhone(page: Page): Promise<void> {
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
}
