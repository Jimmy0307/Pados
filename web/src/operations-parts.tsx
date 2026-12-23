// SPDX-License-Identifier: AGPL-3.0-only
// Small parts that the sections of the Operations page share.
import type { ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { toneOf } from "./operations";
import type { Loaded } from "./product-load";
import { Failed, Loading } from "./product-ui";
import { StatusLabel } from "./status-label";

export type SectionProps = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };

export function Status({ value }: { value: string }): ReactElement {
  return <StatusLabel value={value} tone={toneOf(value)} />;
}

export function Command({ lines }: { lines: string[] }): ReactElement {
  const t = useT();
  return <div className="ops-command"><small>{t("ops.command")}</small><pre tabIndex={0}><code>{lines.join("\n")}</code></pre></div>;
}

export function Answer<T>({ loaded, children }: { loaded: Loaded<T>; children: (data: T) => ReactElement }): ReactElement {
  if (loaded.error) return <Failed error={loaded.error} onRetry={loaded.reload} />;
  return loaded.data ? children(loaded.data) : <Loading />;
}
