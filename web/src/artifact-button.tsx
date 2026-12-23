// SPDX-License-Identifier: AGPL-3.0-only
// Opens one recorded artifact in the viewer. The worker's handoff has no button: the server keeps it from the browser.
import { useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { FileViewer } from "./file-viewer";
import { artifactFile } from "./files";
import { useT } from "./i18n";
import type { JobArtifact } from "./product-api";

type ArtifactButtonProps = { auth: ControlAuth; jobId: string; artifact: JobArtifact };

export function ArtifactButton({ auth, jobId, artifact }: ArtifactButtonProps): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(false);
  if (artifact.artifact_type === "handoff_json") return <small>{t("viewer.handoff")}</small>;
  return <>
    <button className="control-button" type="button" aria-label={t("viewer.openNamed", { name: artifact.artifact_type })} onClick={() => setOpen(true)}>{t("viewer.open")}</button>
    {open && <FileViewer title={artifact.artifact_type} load={() => artifactFile(auth, jobId, artifact.artifact_type, artifact.sha256)} onClose={() => setOpen(false)} />}
  </>;
}
