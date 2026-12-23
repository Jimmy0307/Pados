import type { Page } from "@playwright/test";

// The console's own /api projections answer a paired browser or the control token only, so a mocked page that shows
// data starts from a paired session. Register it after any wider "**/identity/**" route: the last route wins.
export const pairedSession = {
  enabled: true, authenticated: true, device_id: "dev_0123456789abcdef", device_label: "Test browser",
  auth_method: "PAIRING", csrf_token: "synthetic-csrf",
};

export async function mockPairedSession(page: Page): Promise<void> {
  await page.route("**/identity/v1/session", (route) => route.fulfill({ json: pairedSession }));
}
