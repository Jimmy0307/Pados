import { test, expect } from "@playwright/test";
import { env, fitsPhone, live, pairBrowser, shot } from "./live-pairing";
import { openPage } from "./navigation";

// Unmocked: a real server and a simulated company gateway (scripts/dogfood/cloud_e2e.py). The person sees the offer, agrees, and one question leaves.
test("the person approves exactly one question for the cloud model", async ({ page }) => {
  test.skip(!live, "needs scripts/dogfood/cloud_e2e.py");
  await pairBrowser(page, "Playwright cloud");
  await openPage(page, "chat");
  await page.locator("select[name=chat-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  await page.locator("textarea[name=question]").fill("Why does the pump stop?");
  await page.getByRole("button", { name: "本機無法回答？查看雲端選項" }).click();
  const offer = page.getByTestId("cloud-offer-sim-gateway");
  await expect(offer).toContainText("http://127.0.0.1", { timeout: 30_000 });
  await expect(offer).toContainText("USD");
  const send = offer.getByRole("button", { name: "送出這一個問題" });
  await expect(send).toBeDisabled();
  await shot(page, "01-offer");
  await fitsPhone(page);
  await page.setViewportSize({ width: 1280, height: 900 });
  await offer.getByRole("checkbox").check();
  await send.click();
  const answer = page.locator(".chat-answer").last();
  await expect(answer.getByTestId("answer-state")).toHaveText("已完成", { timeout: 60_000 });
  await expect(answer).toContainText("SIMULATED");
  await expect(answer.getByTestId("unverified-label")).toBeVisible();
  await expect(page.getByTestId("cloud-panel")).toHaveCount(0);
  await shot(page, "02-answer");
});
