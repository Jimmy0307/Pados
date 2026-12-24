// SPDX-License-Identifier: AGPL-3.0-only
// Choosing one document of a project by the words of its title. The server searches all of them, so a large collection is
// not cut to its first page; how many more match is said below the list.
import { useDeferredValue, useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { listDocuments, type KnowledgeAccess } from "./knowledge-api";
import { useLoad } from "./product-load";
import { Failed } from "./product-ui";

const SHOWN = 20;
export type Chosen = { id: string; title: string };
type Props = { access: KnowledgeAccess; label: string; value: Chosen | null; onChange: (value: Chosen | null) => void };

export function DocumentPicker({ access, label, value, onChange }: Props): ReactElement {
  const t = useT();
  const [words, setWords] = useState("");
  const asked = useDeferredValue(words.trim());
  const found = useLoad(() => listDocuments(access.auth, access.project, false, 0, SHOWN, undefined, { title: asked }), [access.auth, access.project, asked], access.onSessionLost, { keep: true });
  const { documents = [], total = 0 } = found.data ?? {};
  const listed = value && !documents.some((item) => item.id === value.id) ? [value, ...documents] : documents;
  return <fieldset className="document-picker"><legend>{label}</legend>
    <label>{t("library.pick.search")}<input className="control-input" type="search" maxLength={200} value={words} onChange={(event) => setWords(event.target.value)} /></label>
    <label>{t("library.pick.choose")}<select className="control-input" required value={value?.id ?? ""} onChange={(event) => onChange(listed.find((item) => item.id === event.target.value) ?? null)}>
      <option value="">{t("knowledge.relation.choose")}</option>{listed.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    <small aria-live="polite">{total > SHOWN ? t("library.pick.more", { shown: SHOWN, total }) : t("library.pick.found", { total })}</small>
    {Boolean(found.error) && <Failed error={found.error} onRetry={found.reload} />}
  </fieldset>;
}
