// SPDX-License-Identifier: AGPL-3.0-only
import { expect, test } from "@playwright/test";
import { answerWork } from "./work-fixtures";

// The Start menu entry of the Windows installer opens the page with a one-time pairing code after "#"
// (src/pados/install/desktop.py). The page's own addresses are after "#" too (router.ts): the code must be used once and
// must be neither in the address nor in the history afterwards. Mocked API, no real device.
const paired = {
  enabled: true, authenticated: true, device_id: "dev_0123456789abcdef", device_label: "Test browser", auth_method: "device_pairing",
  expires_at: "2026-11-17T10:00:00Z", idle_expires_at: "2026-11-16T12:00:00Z", csrf_token: "synthetic-csrf-value", providers: [],
};

test("the code of the Start menu link pairs the browser once and leaves the address and the history", async ({ page }) => {
  let session: Record<string, unknown> = { enabled: true, authenticated: false, providers: [] };
  const codes: unknown[] = [];
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects?*", (route) => route.fulfill({ json: { projects: [], pagination: { total: 0 } } }));
  await page.route("**/identity/v1/session", (route) => route.fulfill({ json: session }));
  await answerWork(page, "325f8168-efec-4818-99ac-b00a03d6accd", []);
  await page.route("**/identity/v1/pair", (route) => {
    codes.push(route.request().postDataJSON().pairing_code);
    session = paired;
    return route.fulfill({ json: { device_id: paired.device_id, device_label: paired.device_label, csrf_token: paired.csrf_token,
      expires_at: paired.expires_at, idle_timeout_seconds: 7200 } });
  });

  await page.goto("/operator.html#pair=ABCDE-FGH23");
  await expect(page.locator(".control-identity-side")).toContainText("Test browser");
  expect(page.url()).toContain("#/");
  expect(page.url()).not.toContain("ABCDE");
  await page.reload();
  await expect(page.locator(".control-identity-side")).toContainText("Test browser");
  expect(codes).toEqual(["ABCDE-FGH23"]);
});
