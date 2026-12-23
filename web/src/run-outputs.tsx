// SPDX-License-Identifier: AGPL-3.0-only
// The files a run made, step by step. The server checks each file's digest before it sends it; a file is shown in the
// viewer or saved, never opened as a page.
import { useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { FileViewer } from "./file-viewer";
import { outputFile, type ViewerFile } from "./files";
import { useT } from "./i18n";
import { controlRequest } from "./control-actions";
import { loopIterations } from "./product-api";
import { useLoad } from "./product-load";
import { Section } from "./product-ui";
import { useAction, WorkFailed } from "./work-ui";

export type OutputFile = { job_id: string; name: string; sha256: string };
type Fetcher = typeof fetch | undefined;
const path = (jobId: string): string => `/control/jobs/${encodeURIComponent(jobId)}/outputs`;

export async function loopOutputs(auth: ControlAuth, loopId: string, f?: Fetcher): Promise<OutputFile[]> {
  const { iterations } = await loopIterations(auth, loopId, f);
  const jobs = [...new Set(iterations.flatMap((row) => row.job_id ? [row.job_id] : []))];
  const found = await Promise.all(jobs.map((job) => controlRequest<{ outputs: Array<{ name: string; sha256: string }> }>(path(job), auth, {}, f)
    .then(({ outputs }) => outputs.map(({ name, sha256 }) => ({ job_id: job, name, sha256 })))));
  // A step that was tried again made the same files again: the same name and digest is shown once, the newest job last.
  return [...new Map(found.flat().map((file) => [`${file.name} ${file.sha256}`, file])).values()];
}

function save(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** ``onClose``: the run waits for a person; they have seen what is missing and end it, and the files stay. */
export function RunOutputs({ auth, loopId, onClose }: { auth: ControlAuth; loopId: string; onClose?: () => Promise<void> }): ReactElement | null {
  const t = useT();
  const closing = useAction();
  const files = useLoad(() => loopOutputs(auth, loopId), [auth, loopId]);
  if (files.error) return <WorkFailed error={files.error} onRetry={files.reload} />;
  if (!files.data?.length) return null;
  return <Section title={t("outputs.title")} testId="run-outputs"><p className="control-muted">{t("outputs.detail")}</p>
    {files.data.map((file) => <OutputRow key={`${file.job_id}-${file.name}`} auth={auth} file={file} />)}
    {onClose && <div className="product-actions"><button className="control-button" type="button" disabled={closing.busy} onClick={() => void closing.run(onClose)}>{t("outputs.close")}</button>
      <small className="control-muted">{t("outputs.close.help")}</small></div>}</Section>;
}

/** Text, tables and pictures open in the page; an Office file is only saved. */
const opensHere = (name: string): boolean => /\.(md|txt|csv|json|svg)$/.test(name);

function OutputRow({ auth, file }: { auth: ControlAuth; file: OutputFile }): ReactElement {
  const t = useT();
  const action = useAction();
  const [open, setOpen] = useState(false);
  const load = (): Promise<ViewerFile> => outputFile(auth, file.job_id, file.name);
  return <article className="work-item" data-testid="run-output"><strong>{file.name}</strong> <small className="control-muted product-draft">SHA-256 {file.sha256}</small>
    <div className="product-actions"><button className="control-button product-primary" type="button" aria-label={t("outputs.saveNamed", { name: file.name })} disabled={action.busy} onClick={() => void action.run(async () => save(new Blob([(await load()).data]), file.name))}>{t("outputs.save")}</button>
      {opensHere(file.name) ? <button className="control-button" type="button" aria-label={t("viewer.openNamed", { name: file.name })} onClick={() => setOpen(true)}>{t("viewer.open")}</button> : <small className="control-muted">{t("outputs.saveOnly")}</small>}</div>
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {open && <FileViewer title={file.name} chart={file.name.endsWith(".svg")} load={load} onClose={() => setOpen(false)} />}</article>;
}
