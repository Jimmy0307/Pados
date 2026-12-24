// SPDX-License-Identifier: AGPL-3.0-only
// Words that came from the phone, always marked as such: they can say anything, also that PADOS said it.
import type { ReactElement } from "react";
import { useT } from "./i18n";

export function PhoneQuote({ actor, words }: { actor: string; words: string }): ReactElement {
  const t = useT();
  return <figure className="phone-quote" data-testid="phone-quote"><figcaption>{t("draft.writtenBy", { actor })}</figcaption>
    <blockquote className="product-draft">{words}</blockquote></figure>;
}
