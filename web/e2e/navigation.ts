// SPDX-License-Identifier: AGPL-3.0-only
// The Control Center's navigation, for every spec: a page of the folded group is one click further away.
import type { Page } from "@playwright/test";

/** Opens the folded "advanced" group (does nothing when it is open). */
export async function openAdvanced(page: Page): Promise<void> {
  const group = page.locator('#control-nav [data-fold="advanced"]');
  if (await group.getAttribute("aria-expanded") === "false") await group.click();
}

/** Opens the menu that a phone layout folds the navigation into (does nothing on a wide window). */
export async function openMenu(page: Page): Promise<void> {
  const menu = page.locator(".nav-menu");
  if (await menu.isVisible() && await menu.getAttribute("aria-expanded") === "false") await menu.click();
}

/** Opens a page by its id (web/src/navigation.ts), as a person does: menu on a phone, group, button. */
export async function openPage(page: Page, id: string): Promise<void> {
  await openMenu(page);
  const button = page.locator(`#control-nav [data-page="${id}"]`);
  if (!await button.isVisible()) await openAdvanced(page);
  await button.click();
}
