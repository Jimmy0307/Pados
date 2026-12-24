// SPDX-License-Identifier: AGPL-3.0-only
// The whole text that a person approves. Its last lines say which other computers may get the work, so it is never cut and
// never scrolls inside a small box.
import type { ReactElement } from "react";

export function ApprovalText({ text }: { text: string | null | undefined }): ReactElement | null {
  return text ? <pre className="product-pre approval-text" data-testid="plan-approval">{text}</pre> : null;
}
