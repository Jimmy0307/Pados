// SPDX-License-Identifier: AGPL-3.0-only
// One exact command for the terminal, with a copy button.
import { useState, type ReactElement } from "react";
import { useT } from "./i18n";

export function Command({ text }: { text: string }): ReactElement {
  const t = useT();
  const [copied, setCopied] = useState(false);
  // Without clipboard access the command stays selectable text.
  const copy = () => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => setCopied(false)); };
  return <div className="model-command"><span className="control-muted">{t("models.command")}</span><code data-testid="model-command">{text}</code>
    <button className="control-button" type="button" onClick={copy}>{t(copied ? "models.copied" : "models.copy")}</button></div>;
}
