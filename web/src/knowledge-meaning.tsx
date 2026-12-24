// SPDX-License-Identifier: AGPL-3.0-only
// Search by meaning: is its optional model on this computer, how large is it, where does it come from and under which
// licence. With the control token a person installs it here (./embedding-install.tsx); a paired browser gets the command.
// When the model changed, it offers to index the project again; that job goes on where it stopped.
import type { ReactElement } from "react";
import { isOperatorAuth } from "./control-auth";
import { EmbeddingInstall } from "./embedding-install";
import { useT } from "./i18n";
import { useAction } from "./knowledge-action";
import { reindex, type KnowledgeAccess, type KnowledgeStatus, type SemanticPart } from "./knowledge-api";
import { indexOffer, labelled } from "./knowledge-view";
import { readEmbeddingModel, type InstallPart } from "./local-models-api";
import { useLoad } from "./product-load";
import { Failed } from "./product-ui";
import { formatBytes } from "./resources";

type Props = { access: KnowledgeAccess; status: KnowledgeStatus; onChanged: () => void };

export function SearchByMeaning({ access, status, onChanged }: Props): ReactElement | null {
  const t = useT();
  const action = useAction(access.onSessionLost);
  const { component, index } = status.embedding;
  const missing = Boolean(component) && component?.state !== "INSTALLED";
  const model = useLoad(missing ? () => readEmbeddingModel(access.auth) : null, [access.auth, missing], access.onSessionLost, { keep: true });
  const found = model.data?.embedding;
  const offer = indexOffer(status.embedding);
  if (!component) return null;
  return <div className="knowledge-detail" data-testid="knowledge-meaning">
    {component.state !== "INSTALLED" && <>
      <p>{labelled("knowledge.meaning.state", component.state, t)}</p>
      <p>{t("knowledge.meaning.install", { size: formatBytes(component.download_bytes) })}</p>
      {found && <EmbeddingInstall auth={access.auth} found={found} onReload={model.reload} onDone={onChanged} />}
      {Boolean(model.error) && <Failed error={model.error} onRetry={model.reload} />}
      {isOperatorAuth(access.auth) && <p className="control-muted">{t("embedding.install.command")}</p>}
      <code data-testid="knowledge-meaning-command">{component.command}</code></>}
    {offer && index && <>
      <p>{t(offer, { indexed: index.indexed, passages: index.passages })}</p>
      <button className="control-button" type="button" disabled={action.busy} onClick={() => action.run(() => reindex(access.auth, access.project, null), onChanged)}>{t("knowledge.meaning.reindex")}</button></>}
    {Boolean(action.error) && <Failed error={action.error} />}
    <Parts bytes={component.installed_bytes} parts={found?.offer?.parts ?? component.parts} />
  </div>;
}

function Parts({ bytes, parts }: { bytes: number; parts: readonly (SemanticPart | InstallPart)[] }): ReactElement {
  const t = useT();
  return <details><summary>{t("knowledge.meaning.parts", { size: formatBytes(bytes) })}</summary>
    <ul className="knowledge-list">{parts.map((part) => <li key={part.source}><div>
      <strong>{part.name}</strong>
      <small>{formatBytes(part.bytes)} · {t("knowledge.meaning.license", { license: part.license })} · {t("knowledge.meaning.version", { version: part.version })}</small>
      <small>{t("knowledge.meaning.source")} <code>{part.source}</code></small>
      {"sha256" in part && <small>{t("embedding.install.hash")} <code>{part.sha256}</code></small>}
    </div></li>)}</ul></details>;
}
