// SPDX-License-Identifier: AGPL-3.0-only
// The files a run made, step by step. The server checks each file's digest before it sends it; a file is shown as text or
// saved, never opened as a page.
import { useState, type ReactElement } from "react";
import { authorizedInit, type ControlAuth } from "./control-auth";
import { HttpError, newRequestId } from "./http";
import { useT } from "./i18n";
import { isLocalPage } from "./local-page";
import { controlRequest, LOCAL_ONLY } from "./control-actions";
import { loopIterations } from "./product-api";
import { useLoad } from "./product-load";
import { Section } from "./product-ui";
import { useAction, WorkFailed } from "./work-ui";

export type OutputFile = { job_id: string; name: string; sha256: string };
type Fetcher = typeof fetch | undefined;
const PREVIEW_CHARS = 20_000;
const path = (jobId: string): string => `/control/jobs/${encodeURIComponent(jobId)}/outputs`;

export async function loopOutputs(auth: ControlAuth, loopId: string, f?: Fetcher): Promise<OutputFile[]> {
  const { iterations } = await loopIterations(auth, loopId, f);
  const jobs = [...new Set(iterations.flatMap((row) => row.job_id ? [row.job_id] : []))];
  const found = await Promise.all(jobs.map((job) => controlRequest<{ outputs: Array<{ name: string; sha256: string }> }>(path(job), auth, {}, f)
    .then(({ outputs }) => outputs.map(({ name, sha256 }) => ({ job_id: job, name, sha256 })))));
  return found.flat();
}

export async function readOutput(auth: ControlAuth, file: OutputFile, fetcher: typeof fetch = fetch): Promise<Blob> {
  if (!isLocalPage()) throw new Error(LOCAL_ONLY);
  const response = await fetcher(`${path(file.job_id)}/${encodeURIComponent(file.name)}`, authorizedInit(auth, { headers: { Accept: "*/*" } }));
  if (response.ok) return response.blob();
  const body: unknown = await response.json().catch(() => null);
  const code = typeof body === "object" && body !== null && "detail" in body && typeof body.detail === "string" ? body.detail : `HTTP_${response.status}`;
  throw new HttpError("SERVER_ERROR", response.status, code, response.headers.get("X-Request-ID") ?? newRequestId(), false, "NO", body);
}

function save(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function RunOutputs({ auth, loopId }: { auth: ControlAuth; loopId: string }): ReactElement | null {
  const t = useT();
  const files = useLoad(() => loopOutputs(auth, loopId), [auth, loopId]);
  if (files.error) return <WorkFailed error={files.error} onRetry={files.reload} />;
  if (!files.data?.length) return null;
  return <Section title={t("outputs.title")} testId="run-outputs"><p className="control-muted">{t("outputs.detail")}</p>
    {files.data.map((file) => <OutputRow key={`${file.job_id}-${file.name}`} auth={auth} file={file} />)}</Section>;
}

function OutputRow({ auth, file }: { auth: ControlAuth; file: OutputFile }): ReactElement {
  const t = useT();
  const action = useAction();
  const [text, setText] = useState<string | null>(null);
  const show = (): void => { if (text !== null) return setText(null); void action.run(async () => { setText(await (await readOutput(auth, file)).text()); }); };
  return <article className="work-item" data-testid="run-output"><strong>{file.name}</strong> <small className="control-muted product-draft">SHA-256 {file.sha256}</small>
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={action.busy} onClick={() => void action.run(async () => save(await readOutput(auth, file), file.name))}>{t("outputs.save")}</button>
      <button className="control-button" type="button" disabled={action.busy} aria-expanded={text !== null} onClick={show}>{t(text === null ? "outputs.show" : "outputs.hide")}</button></div>
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {text !== null && <><pre className="product-pre" data-testid="output-text">{text.slice(0, PREVIEW_CHARS)}</pre>{text.length > PREVIEW_CHARS && <small className="control-muted">{t("outputs.cut")}</small>}</>}</article>;
}
