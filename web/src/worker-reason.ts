// SPDX-License-Identifier: AGPL-3.0-only
// Why a coding program or a runtime is not available, in words. The server's reason is a short English text of its own
// check, or whatever the program or the operating system said; none of that belongs on the page as it is.
import type { MessageKey } from "./i18n";

const KNOWN: Record<string, MessageKey> = {
  "executable not found": "models.worker.reason.missing",
  "version check failed": "models.worker.reason.failed",
  "configured model not in allowlist": "models.worker.reason.notAllowed",
  "no local models listed": "models.worker.reason.noModels",
};

export function workerReasonKey(reason: string): MessageKey | null {
  const text = reason.trim();
  return text ? KNOWN[text] ?? "models.worker.reason.other" : null;
}
