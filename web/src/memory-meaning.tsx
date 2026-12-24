// SPDX-License-Identifier: AGPL-3.0-only
// How memories are searched right now: with the local model or by their words only, and why. The model reads new texts when
// the person asks for it, a few in each request, so the button can go on where it stopped.
import { useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { labelled } from "./knowledge-view";
import { indexMemories, type MemorySearch } from "./memory-api";
import { useAction, WorkFailed, type Access } from "./work-ui";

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
