// SPDX-License-Identifier: AGPL-3.0-only
// How memories are searched right now: with the local model or by their words only, and why. The server lets the
// model read new texts by itself; the button does it at once, a few in each request, and goes on where it stopped.
import { useState, type ReactElement } from "react";
import { useT, type Translate } from "./i18n";
import { labelled } from "./knowledge-view";
import { indexMemories, type MemorySearch } from "./memory-api";
import { useAction, WorkFailed, type Access } from "./work-ui";

export type MemoryWay = { mode: "HYBRID" | "KEYWORD"; reason: string | null };

/** How the memories of a search or of a step were looked for, in words. */
export const memoryWay = (t: Translate, way: MemoryWay): string =>
  [t(`library.memory.way.${way.mode}`), way.reason ? labelled("knowledge.meaning.state", way.reason, t) : ""].filter(Boolean).join(" ");

type Props = Access & { projectId: string; search: MemorySearch; onIndexed: () => void };

export function MemorySearchState({ auth, onSessionLost, projectId, search, onIndexed }: Props): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [now, setNow] = useState<MemorySearch | null>(null);
  const shown = action.busy && now ? now : search;
  const index = async (): Promise<void> => {
    let last = search;
    for (let read = -1; !last.reason && last.indexed < last.total && last.indexed !== read;) {
      read = last.indexed;
      last = (await indexMemories(auth, projectId)).search;
      setNow(last);
    }
    onIndexed();
  };
  if (shown.reason) return <p className="control-muted" data-testid="memory-search-state">{t("library.memory.words")} {labelled("knowledge.meaning.state", shown.reason, t)}</p>;
  return <div data-testid="memory-search-state"><p className="control-muted">{t(shown.indexed ? "library.memory.meaning" : "library.memory.unread", { indexed: shown.indexed, total: shown.total })}</p>
    {shown.indexed < shown.total && <button className="control-button" type="button" disabled={action.busy} onClick={() => { void action.run(index); }}>{t("library.memory.read")}</button>}
    {Boolean(action.error) && <WorkFailed error={action.error} />}</div>;
}
