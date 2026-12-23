import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";

// A live run reads the console's own projections with the control token of that PADOS (PADOS_E2E_TOKEN_FILE names the
// file). The value goes only into the request header and the page's token box, never into a message.
function controlToken(): string {
  const file = process.env.PADOS_E2E_TOKEN_FILE;
  if (!file) throw new Error("PADOS_E2E_TOKEN_FILE is required for this live run");
  return readFileSync(file, "utf8").trim();
}

export async function readLive<T>(page: Page, path: string): Promise<T> {
  const answer = await page.request.get(path, { headers: { "X-PADOS-Control-Token": controlToken() } });
  if (!answer.ok()) throw new Error(`${path} answered ${answer.status()}`);
  return await answer.json() as T;
}

export async function enterControlToken(page: Page): Promise<void> {
  await page.locator("input[name=control-token]").fill(controlToken());
  await page.locator("input[name=control-token]").press("Enter");
}
