// SPDX-License-Identifier: AGPL-3.0-only
// A SOFTWARE AUTHENTICATOR: Chromium's virtual authenticator with user verification. It is no evidence for Windows
// Hello or a physical key, and it never opens a prompt of the operating system.
import type { CDPSession, Page } from "@playwright/test";

export type VirtualKey = { cdp: CDPSession; id: string };

export async function addVirtualKey(page: Page): Promise<VirtualKey> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  const { authenticatorId } = await cdp.send("WebAuthn.addVirtualAuthenticator", { options: {
    protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });
  return { cdp, id: authenticatorId };
}
