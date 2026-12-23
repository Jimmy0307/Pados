// SPDX-License-Identifier: AGPL-3.0-only
// Pairs a real browser with an installed PADOS and opens every page of its Control Center, wide and phone sized.
// Used by continuous_e2e.py. Environment: PADOS_WALK_URL, PADOS_WALK_CODE (one-time pairing code), PADOS_WALK_OUT,
// PADOS_WALK_TEXT (a text that must be seen on some page: it shows that the pages have real data).
// Prints one JSON object. Every failed request, script error, page that keeps loading, empty page and sideways overflow is a problem.
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const { chromium } = createRequire(new URL("../../web/package.json", import.meta.url))("@playwright/test");
const { PADOS_WALK_URL: url, PADOS_WALK_CODE: code, PADOS_WALK_OUT: out, PADOS_WALK_TEXT: expected } = process.env;
const LOADING = "載入中|正在載入"; // the loading texts of web/src/i18n
const SIZES = [{ name: "wide", width: 1366, height: 900 }, { name: "phone", width: 390, height: 844 }];

async function open(page) {
  await page.goto(`${url}/ui/operator.html`);
  await page.getByRole("button", { name: "Control Center" }).click();
}

async function choose(page, index) {
  const menu = page.locator("button.nav-menu");
  if (await menu.isVisible()) await menu.click();
  const button = page.locator("#control-nav button").nth(index);
  const label = (await button.innerText()).trim();
  await button.click();
  return label;
}

async function pair(page) {
  await open(page);
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "新增工作需求" }).click();
  await page.locator("input[name=pairing-code]").fill(code);
  await page.locator("input[name=device-label]").fill("Installed walk");
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await page.getByText("已配對為 Installed walk").first().waitFor();
}

async function walk(page, size, problems) {
  await page.setViewportSize(size);
  await open(page);
  const pages = [];
  const count = await page.locator("#control-nav button").count();
  for (let index = 0; index < count; index += 1) {
    const label = await choose(page, index);
    await page.waitForTimeout(300); // the page starts its requests
    const ready = await page.waitForFunction((loading) => !new RegExp(loading).test(document.body.innerText), LOADING,
      { timeout: 45_000 }).then(() => true, () => false);
    if (!ready) problems.push(`${size.name} ${label}: still loading after 45 s`);
    const seen = await page.evaluate(() => ({
      text: document.body.innerText, over: document.documentElement.scrollWidth - document.documentElement.clientWidth }));
    if (seen.over > 0) problems.push(`${size.name} ${label}: ${seen.over} px too wide`);
    if (seen.text.length < 80) problems.push(`${size.name} ${label}: empty`);
    await page.screenshot({ path: path.join(out, `${size.name}-${String(index + 1).padStart(2, "0")}.png`), fullPage: true });
    pages.push({ label, data: seen.text.includes(expected) });
  }
  return pages;
}

mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const problems = [];
let result = {};
try {
  const page = await (await browser.newContext({ locale: "zh-TW" })).newPage();
  await pair(page);
  page.on("pageerror", (error) => problems.push(`script: ${error.message.slice(0, 200)}`));
  page.on("response", (item) => { if (item.status() >= 400) problems.push(`${item.status()} ${new URL(item.url()).pathname}`); });
  for (const size of SIZES) result = { ...result, [size.name]: await walk(page, size, problems) };
} catch (error) {
  problems.push(`stopped: ${String(error.message).replaceAll(code, "[code]").slice(0, 400)}`);
} finally {
  await browser.close();
}
const pages = Object.values(result).flat();
if (!pages.some((item) => item.data)) problems.push("the project was on no page");
console.log(JSON.stringify({ pages: pages.length, with_data: pages.filter((item) => item.data).length,
  labels: (result.wide ?? []).map((item) => item.label), problems: [...new Set(problems)] }));
process.exitCode = problems.length === 0 && pages.length > 0 ? 0 : 1;
