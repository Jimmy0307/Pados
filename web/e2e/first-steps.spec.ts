import { expect, test } from "@playwright/test";
import { openPage } from "./navigation";
import { mockShell } from "./shell-fixture";

// Mocked API: the checklist of a new installation, and a pairing code for another browser.
test("the first steps come from the server, open the page that does them, and stay hidden once hidden", async ({ page }) => {
  await mockShell(page);
  await page.goto("/operator.html");
  const steps = page.getByTestId("first-steps");
  await expect(steps.locator("li")).toHaveCount(6);
  await expect(steps.locator('[data-state="done"]')).toHaveCount(3);  // paired, a project, a goal
  await expect(steps.locator('[data-step="key"]')).toHaveAttribute("data-state", "open");
  await expect(steps.locator('[data-step="model"]')).toHaveAttribute("data-state", "open");
  await expect(steps.locator('[data-step="document"]')).toHaveAttribute("data-state", "unknown");  // no answer is not "to do"
  await steps.getByRole("link", { name: "連接並測量模型" }).click();
  await expect(page).toHaveURL(/#\/models$/);
  await expect(steps).toHaveCount(0);
  await page.goBack();
  await steps.getByRole("button", { name: "隱藏" }).click();
  await page.reload();
  await expect(page.getByRole("button", { name: "顯示開始使用的步驟" })).toBeVisible();
  await expect(steps).toHaveCount(0);
  await page.getByRole("button", { name: "顯示開始使用的步驟" }).click();
  await expect(steps).toBeVisible();
});

test("a browser that is not paired is asked to pair first", async ({ page }) => {
  await mockShell(page, { paired: false });
  await page.goto("/operator.html");
  const steps = page.getByTestId("first-steps");
  await expect(steps.locator('[data-step="pair"]')).toHaveAttribute("data-state", "open");
  await expect(steps.locator('[data-state="done"]')).toHaveCount(0);
});

test("a pairing code for another browser takes the control token for that one request, and keeps nothing", async ({ page }) => {
  await mockShell(page);
  const sent: Record<string, string>[] = [];
  let refuse = true;
  await page.route("**/identity/v1/pairing-codes", (route) => {
    sent.push(route.request().headers());
    return refuse ? route.fulfill({ status: 403, json: { detail: "CONTROL_TOKEN_INVALID" } })
      : route.fulfill({ json: { pairing_code: "ABCDE-FGHJK", expires_at: new Date(Date.now() + 4_000).toISOString() } });
  });
  await page.goto("/operator.html");
  await openPage(page, "identity");
  const card = page.getByTestId("pairing-code");
  const typed = card.locator("input[name=pairing-token]");
  await expect(card.getByRole("button", { name: "建立配對碼" })).toBeDisabled();
  await typed.fill("synthetic-control-value");
  await card.getByRole("button", { name: "建立配對碼" }).click();
  await expect(card.getByRole("alert")).toContainText("CONTROL_TOKEN_INVALID");
  await expect(typed).toHaveValue("");
  refuse = false;
  await typed.fill("synthetic-control-value");
  await typed.press("Enter");
  await expect(card.getByText("ABCDE-FGHJK")).toBeVisible();
  expect(sent[1]["x-pados-control-token"]).toBe("synthetic-control-value");
  expect(sent[1]["x-pados-csrf"]).toBeUndefined();
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }) + location.href);
  expect(stored).not.toContain("synthetic-control-value");
  await expect(card.getByText("ABCDE-FGHJK")).toHaveCount(0, { timeout: 8_000 });  // gone when it stops working
});
