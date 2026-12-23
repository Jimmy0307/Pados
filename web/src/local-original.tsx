// SPDX-License-Identifier: AGPL-3.0-only
// PADOS keeps a document's text, not its file. The person can choose the original on this computer and look at it here:
// it is compared with the recorded SHA-256 and is never sent anywhere.
import { useState, type ReactElement } from "react";
import { FileViewer } from "./file-viewer";
import { sha256Of } from "./files";
import { useT } from "./i18n";

const TYPES: Readonly<Record<string, string>> = { pdf: "application/pdf", md: "text/markdown", txt: "text/plain", csv: "text/csv", json: "application/json",
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", webp: "image/webp", gif: "image/gif" };

type Chosen = { name: string; sha256: string; data: Uint8Array<ArrayBuffer> };

export function LocalOriginal({ contentHash }: { contentHash: string }): ReactElement {
  const t = useT();
  const [chosen, setChosen] = useState<Chosen | null>(null);
  const [asked, setAsked] = useState(false);
  const [failed, setFailed] = useState(false);
  const choose = async (file: File | undefined): Promise<void> => {
    if (!file) return;
    try {
      const data = new Uint8Array(await file.arrayBuffer());
      setChosen({ name: file.name, sha256: await sha256Of(data), data });
      setFailed(false);
    } catch {
      setFailed(true);
    }
  };
  const same = chosen !== null && contentHash.toLowerCase().endsWith(chosen.sha256);
  return <div className="local-original">
    <button className="link-button" type="button" aria-expanded={asked} onClick={() => setAsked(!asked)}>{t("viewer.local.open")}</button>
    {asked && <label>{t("viewer.local.help")}<input className="control-input" type="file" onChange={(event) => { const input = event.target; void choose(input.files?.[0]).then(() => { input.value = ""; }); }} /></label>}
    {failed && <p role="alert">{t("viewer.other")}</p>}
    {chosen && <FileViewer key={chosen.sha256} title={chosen.name} note={t(same ? "viewer.local.same" : "viewer.local.other")} onClose={() => setChosen(null)}
      load={() => Promise.resolve({ ...chosen, mediaType: TYPES[chosen.name.split(".").pop()?.toLowerCase() ?? ""] ?? "application/octet-stream" })} />}
  </div>;
}
