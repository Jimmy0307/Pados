// SPDX-License-Identifier: AGPL-3.0-only
// Search by meaning: is its optional model on this computer, how large is it, where does it come from and under which
// licence. The page never starts the download: it shows the command, because a person at the computer has to agree.
// When the model changed, it offers to index the project again; that job goes on where it stopped.
import type { ReactElement } from "react";
import { useT } from "./i18n";
import { useAction } from "./knowledge-action";
import { reindex, type KnowledgeAccess, type KnowledgeStatus, type SemanticComponent } from "./knowledge-api";
import { indexOffer, labelled } from "./knowledge-view";
import { Failed } from "./product-ui";
import { formatBytes } from "./resources";

type Props = { access: KnowledgeAccess; status: KnowledgeStatus; onChanged: () => void };

export function SearchByMeaning({ access, status, onChanged }: Props): ReactElement | null {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const { component, index } = status.embedding;
  const offer = indexOffer(status.embedding);
  if (!component) return null;
  return <div className="knowledge-detail" data-testid="knowledge-meaning">
    {component.state !== "INSTALLED" && <>
      <p>{labelled("knowledge.meaning.state", component.state, t)}</p>
      <p>{t("knowledge.meaning.install", { size: formatBytes(component.download_bytes) })}</p>
      <code data-testid="knowledge-meaning-command">{component.command}</code></>}
    {offer && index && <>
      <p>{t(offer, { indexed: index.indexed, passages: index.passages })}</p>
      <button className="control-button" type="button" disabled={action.busy} onClick={() => action.run(() => reindex(access.auth, access.project, null), onChanged)}>{t("knowledge.meaning.reindex")}</button></>}
    {Boolean(action.error) && <Failed error={action.error} />}
    <Parts component={component} />
  </div>;
}

function Parts({ component }: { component: SemanticComponent }): ReactElement {
  const t = useT();
  return <details><summary>{t("knowledge.meaning.parts", { size: formatBytes(component.installed_bytes) })}</summary>
    <ul className="knowledge-list">{component.parts.map((part) => <li key={part.source}><div>
      <strong>{part.name}</strong>
      <small>{formatBytes(part.bytes)} · {t("knowledge.meaning.license", { license: part.license })} · {t("knowledge.meaning.version", { version: part.version })}</small>
      <small>{t("knowledge.meaning.source")} <code>{part.source}</code></small>
    </div></li>)}</ul></details>;
}
