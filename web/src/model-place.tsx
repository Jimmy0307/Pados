// SPDX-License-Identifier: AGPL-3.0-only
// Where a model runs and what kind of number its memory is: the graphics card, partly, or the processor only.
import type { ReactElement } from "react";
import type { Placement, ServerDevices } from "./ai-options-api";
import { Command } from "./command-text";
import { hasMessage, useT } from "./i18n";
import type { ModelMemory } from "./runtime-api";

const TONES = { ON_CARD: "ok", PARTLY: "warning", PROCESSOR_ONLY: "warning", UNKNOWN: "unknown" } as const;

export function Place({ found }: { found: Placement | null }): ReactElement {
  const t = useT();
  const place = found && Object.hasOwn(TONES, found.place) ? found.place as keyof typeof TONES : "UNKNOWN";
  const reason = `place.reason.${found?.reason}`;
  return <div data-testid="model-place"><p><span className={`control-status control-status-${TONES[place]}`}>{t(`place.${place}`)}</span></p>
    {hasMessage(reason) && <p>{t(reason)}</p>}
    {found && found.card_mib !== null && found.host_mib !== null && <p className="control-muted">{t("place.sizes", { card: found.card_mib, host: found.host_mib })}</p>}</div>;
}

/** What the server program answered when a person asked it at the terminal. The page itself never starts a program. */
export function Devices({ found }: { found: ServerDevices }): ReactElement {
  const t = useT();
  if (found.names === null) return <p className="control-muted" data-testid="server-devices">{t("place.devices.notAsked")}</p>;
  if (!found.names.length) return <p className="product-state product-state-blocked" data-testid="server-devices">{t("place.devices.none")}</p>;
  return <p data-testid="server-devices">{t("place.devices", { names: found.names.join(", ") })}</p>;
}

export function MeasuredMemory({ memory }: { memory: ModelMemory }): ReactElement {
  const t = useT();
  return <div className="control-muted" data-testid="model-memory"><p>{t(`memoryBasis.${memory.basis}`, { mib: memory.mib, least: memory.at_least_mib ?? memory.mib })}</p>
    {memory.command && <Command text={memory.command} />}</div>;
}
