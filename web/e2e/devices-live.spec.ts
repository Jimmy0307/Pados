import { test, expect } from "@playwright/test";
import { env, fitsPhone, live, pairBrowser, shot } from "./live-pairing";
import { openPage } from "./navigation";

// Unmocked: a real server and a second PADOS on this computer (scripts/dogfood/device_e2e.py).
test("the page shows the device, its project and the work it did", async ({ page }) => {
  test.skip(!live, "needs scripts/dogfood/device_e2e.py");
  await pairBrowser(page, "Playwright devices");
  await openPage(page, "devices");
  const device = page.getByTestId(`device-${env("PADOS_E2E_NODE_ID")}`);
  await expect(device).toContainText(env("PADOS_E2E_DEVICE_NAME"), { timeout: 30_000 });
  await expect(device).toContainText(env("PADOS_E2E_PROJECT_NAME"));
  await expect(page.getByTestId("device-job").first()).toBeVisible();
  await shot(page, "01-devices");
  await fitsPhone(page);
  await shot(page, "02-phone");
});
