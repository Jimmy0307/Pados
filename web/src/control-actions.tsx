// SPDX-License-Identifier: AGPL-3.0-only
// Local Control Center actions over the existing control API: create a work request, and review and decide an
// ordinary (work package) approval. Nothing here is a new authority. Every write goes to the same /control routes the
// CLI scripts use, with the same control token (X-PADOS-Control-Token), and the server decides what is allowed:
// an approval that backs a ResultCandidate is refused there (RESULT_ACCEPTANCE_REQUIRES_STEP_UP) and is decided only
// in the Remote console with a fresh WebAuthn step-up. A decision is sent only after the person confirms the exact
// approval, project, summary and version. The token lives in this page's memory only; it is never stored.
// When this browser is paired (docs/identity/UNIFIED_IDENTITY_SESSION_DESIGN.md §3), the same requests go without any
// control token. The HttpOnly session cookie travels by itself and every write carries X-PADOS-CSRF (control-auth.ts).
// A session that turns out expired, revoked or refused is reported and read again; the write is never retried.
import { useEffect, useState, type FormEvent, type ReactElement } from "react";
import { HttpError, describeFailure, requestJson } from "./http";
import { inboxAction, pageHref } from "./page-links";
import { authDescription, authorizedInit, hasControlAuth, type ControlAuth } from "./control-auth";
import { hasMessage, useT, type MessageKey, type Translate } from "./i18n";
import { message, say, type Message } from "./i18n/message";
import { RichText, useFormatDate } from "./i18n/page-locale";
import { hasIdentityMessage, identityFailure, isSessionLost } from "./identity";
import { isLocalPage } from "./local-page";
import type { DecisionInboxItem, Project } from "./api";
import { StatusLabel, statusText } from "./status-label";

export { CONTROL_TOKEN_HEADER } from "./control-auth";
export { isLocalPage } from "./local-page";
export const LOCAL_ONLY = "CONTROL_TOKEN_LOCAL_ONLY";
export type ApprovalVerb = "approve" | "reject" | "revise";

type ApprovalSubject = {
  request_id?: string;
  actor?: { surfaces?: string[]; worker_types?: string[] };
  operations?: Array<{ capability_id?: string; command_id?: string | null; max_risk_level?: string; step_sequence?: number | null }>;
};

export type ControlApproval = {
  id: string;
  project_id: string;
  status: string;
  version: number | string;
  proposal_summary?: string | null;
  proposal_hash?: string | null;
  subject_kind?: string | null;
  subject_json?: ApprovalSubject | null;
  expires_at?: string | null;
  created_at?: string | null;
};

function idempotencyKey(prefix: string): string {
  const bytes = new Uint8Array(12);
  globalThis.crypto.getRandomValues(bytes);
  return `${prefix}-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/**
 * A /control request with the operator's control token, or with this browser's paired session (then no token, only the cookie,
 * plus X-PADOS-CSRF on writes). Errors keep the server's pados.error.v1 code.
 */
export function controlRequest<T>(path: string, auth: ControlAuth, init: RequestInit = {}, fetcher?: typeof fetch): Promise<T> {
  // A build of this page served from any other host (a static site) must never carry the token to that host.
  if (!isLocalPage()) return Promise.reject(new Error(`${LOCAL_ONLY}: open the console on this computer (127.0.0.1)`));
  return requestJson<T>(path, authorizedInit(auth, init), fetcher ? { fetcher } : {});
}

/** A failed control call in plain words: identity codes and the step-up refusal get their guidance. */
export function controlFailure(error: unknown, t: Translate): string {
  return error instanceof HttpError && hasIdentityMessage(error.code) ? identityFailure(error, t) : describeFailure(error, t);
}

function capabilityText(t: Translate, id: string): string {
  const key = `cap.${id}`;
  return hasMessage(key) ? t(key) : id;
}

// The capabilities a work request may name (pados.worker.schemas.CapabilityId). Naming one makes the server record
// the request as a task the later plan can bind to; it grants nothing: approval and routing still decide.
export const WORK_CAPABILITIES: { id: string; label: MessageKey }[] = [
  { id: "RUN_STATIC_ANALYSIS", label: "cap.RUN_STATIC_ANALYSIS" },
  { id: "RUN_TESTS", label: "cap.RUN_TESTS" },
  { id: "READ_REPOSITORY", label: "cap.READ_REPOSITORY" },
  { id: "SEARCH_CONTEXT", label: "cap.SEARCH_CONTEXT" },
  { id: "SUMMARIZE", label: "cap.SUMMARIZE" },
  { id: "CLASSIFY_REQUEST", label: "cap.CLASSIFY_REQUEST" },
  { id: "GENERATE_DOCUMENT_DRAFT", label: "cap.GENERATE_DOCUMENT_DRAFT" },
  { id: "MODIFY_MARKDOWN", label: "cap.MODIFY_MARKDOWN" },
  { id: "MODIFY_CODE", label: "cap.MODIFY_CODE" },
  { id: "RUN_MIGRATIONS", label: "cap.RUN_MIGRATIONS" },
  { id: "BUILD_RELEASE", label: "cap.BUILD_RELEASE" },
  { id: "AUDIT_RELEASE", label: "cap.AUDIT_RELEASE" },
  { id: "CREATE_ARTIFACT", label: "cap.CREATE_ARTIFACT" },
];
// The title and text become the task's goal, which holds at most 2000 characters.
export const WORK_TEXT_MAX_LENGTH = 1600;

// What a person can do about a refused capture (control.work_request_capture); other failures speak for themselves.
const CAPTURE_HINTS: Record<string, MessageKey> = {
  TASK_ENVELOPE_SCOPE_VERSION_UNAVAILABLE: "capture.scopeUnavailable",
  TASK_INTENT_TOO_LONG: "capture.tooLong",
  WORK_REQUEST_IDEMPOTENCY_CONTENT_CONFLICT: "capture.contentConflict",
};

export function workRequestFailure(error: unknown, t: Translate): string {
  const hint = error instanceof HttpError ? CAPTURE_HINTS[error.code] : undefined;
  return hint ? `${describeFailure(error, t)} ${t(hint)}` : controlFailure(error, t);
}

export function createWorkRequest(auth: ControlAuth, projectId: string, title: string, body: string,
                                  fetcher?: typeof fetch, key: string = idempotencyKey("web-work"), capability?: string,
): Promise<{ work_request: { id: string; status?: string } }> {
  const payload = { project_id: projectId, title, body, idempotency_key: key, ...(capability ? { requested_capability: capability } : {}) };
  return controlRequest("/control/work-requests", auth, {
    method: "POST",
    body: JSON.stringify(payload),
  }, fetcher);
}

export function getApproval(auth: ControlAuth, approvalId: string, fetcher?: typeof fetch): Promise<{ approval: ControlApproval }> {
  return controlRequest(`/control/approvals/${encodeURIComponent(approvalId)}`, auth, {}, fetcher);
}

export function decideApproval(auth: ControlAuth, approval: ControlApproval, verb: ApprovalVerb, reason: string,
                               fetcher?: typeof fetch): Promise<{ approval: ControlApproval }> {
  return controlRequest(`/control/approvals/${encodeURIComponent(approval.id)}/${verb}`, auth, {
    method: "POST",
    body: JSON.stringify({ version: Number(approval.version), reason, idempotency_key: idempotencyKey(`web-${verb}`) }),
  }, fetcher);
}

/** What the approval would authorize, one line per operation (capability, command, maximum risk). */
export function describeSubject(approval: ControlApproval, t: Translate): string[] {
  const subject = approval.subject_json;
  if (!subject) return [approval.subject_kind ? t("subject.unreadable", { kind: approval.subject_kind }) : t("subject.none")];
  const operations = (subject.operations ?? []).map((operation) =>
    t("subject.operation", { operation: `${capabilityText(t, operation.capability_id ?? "?")}${operation.command_id ? ` ${operation.command_id}` : ""}`,
      risk: operation.max_risk_level ? t("subject.risk", { code: operation.max_risk_level, words: statusText(t, operation.max_risk_level) }) : "?" }));
  return [t("subject.request", { request: subject.request_id ?? "?", workers: (subject.actor?.worker_types ?? []).join(", ") || "?" }), ...operations];
}

/** The text a person confirms before a decision is sent: what exactly is being decided. */
export function decisionPrompt(approval: ControlApproval, verb: ApprovalVerb, auth: ControlAuth, t: Translate): string {
  return [
    t(`prompt.${verb}`, { id: approval.id }),
    t("prompt.context", { project: approval.project_id, version: approval.version, subject: approval.subject_kind || t("prompt.noSubject") }),
    ...describeSubject(approval, t),
    t("prompt.summary", { summary: (approval.proposal_summary || "").slice(0, 300) }),
    "",
    t("prompt.continue", { auth: authDescription(auth, t) }),
  ].join("\n");
}

export function ControlTokenPanel({ controlValue, onChange, local = isLocalPage() }: { controlValue: string; onChange: (value: string) => void; local?: boolean }): ReactElement {
  const t = useT();
  const [draft, setDraft] = useState("");
  if (!local) {
    return <p className="control-error" role="alert">{t("token.otherHost")}</p>;
  }
  if (controlValue) {
    return <div className="control-row control-token"><span>{t("token.entered")}</span>
      <button className="control-button" type="button" onClick={() => onChange("")}>{t("token.forget")}</button></div>;
  }
  return <form className="control-token" aria-label={t("token.label")} onSubmit={(event) => { event.preventDefault(); onChange(draft.trim()); setDraft(""); }}>
    <label>{t("token.label")} <small>{t("token.help")}</small>
      <input className="control-input" name="control-token" type="password" autoComplete="off" value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
    <button className="control-button" type="submit" disabled={!draft.trim()}>{t("token.use")}</button>
  </form>;
}

/** What a write page asks for when it cannot make a change yet. */
export function missingAuthText(pairingOffered: boolean, t: Translate): string {
  return t(pairingOffered ? "auth.missing.pairing" : "auth.missing.token");
}

type WriteProps = { auth: ControlAuth; pairingOffered?: boolean; onSessionLost?: (error: unknown) => void };

export function WorkRequestPage({ auth, projects, pairingOffered = false, onSessionLost }: WriteProps & { projects: Project[] }): ReactElement {
  const t = useT();
  const [projectId, setProjectId] = useState("");
  // One key per request being written: a retry after an unknown outcome is the same request, not a second one.
  const [requestKey, setRequestKey] = useState(() => idempotencyKey("web-work"));
  const [notice, setNotice] = useState<Message | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setBusy(true);
    setNotice(null);
    try {
      const result = await createWorkRequest(auth, projectId, String(form.get("title") || ""), String(form.get("body") || ""),
        undefined, requestKey, String(form.get("capability") || ""));
      setCreated(result.work_request.id);
      setRequestKey(idempotencyKey("web-work"));
      formElement.reset();
    } catch (error) {
      setNotice(message((translate) => translate("request.failed", { reason: workRequestFailure(error, translate) })));
      if (isSessionLost(error)) onSessionLost?.(error);  // read the session again; never resend the write
    } finally {
      setBusy(false);
    }
  }
  return <section className="control-card"><h2>{t("newWork.title")}</h2>
    <p className="control-muted">{t("request.help")}</p>
    {!projects.length && hasControlAuth(auth) && <p className="control-muted">{t("request.noProjects")}</p>}
    <form className="control-form" aria-label={t("newWork.title")} onSubmit={(event) => void submit(event)}>
      <label>{t("request.project")}<select className="control-input" required value={projectId} onChange={(event) => setProjectId(event.target.value)}>
        <option value="">{t("request.chooseProject")}</option>
        {projects.map((project) => <option key={project.id} value={project.id}>{project.name || project.slug || project.id}</option>)}
      </select></label>
      <label>{t("request.title")}<input className="control-input" name="title" required maxLength={300} /></label>
      <label>{t("request.capability")}<select className="control-input" name="capability" required defaultValue="">
        <option value="">{t("request.chooseCapability")}</option>
        {WORK_CAPABILITIES.map((item) => <option key={item.id} value={item.id}>{t(item.label)}</option>)}
      </select></label>
      <label>{t("request.body")}<textarea className="control-input" name="body" required rows={5} maxLength={WORK_TEXT_MAX_LENGTH} /></label>
      <button className="control-button" type="submit" disabled={!hasControlAuth(auth) || busy}>{hasControlAuth(auth) ? t("request.submit") : missingAuthText(pairingOffered, t)}</button>
    </form>
    {created && <p role="status">{t("request.created", { id: created })}</p>}
    {notice && <p className="control-error" role="alert">{notice.render(t)}</p>}
  </section>;
}

/** What the person has to do, in the page's language by the item's type; the server's own sentence stays in the tooltip. */
export function InboxNeeds({ item }: { item: DecisionInboxItem }): ReactElement {
  const t = useT();
  const key = `inbox.needs.${item.open?.surface === "REMOTE_CONSOLE" ? "RESULT" : item.type}`;
  return <span title={item.required_human_action}>{hasMessage(key) ? t(key) : item.required_human_action}</span>;
}

export function ApprovalsPage({ auth, items, focus, pairingOffered = false, onSessionLost }: WriteProps & { items: DecisionInboxItem[]; focus: string | null }): ReactElement {
  const t = useT();
  const approvals = items.filter((item) => item.type === "APPROVAL");
  const [selected, setSelected] = useState<string | null>(focus);
  useEffect(() => setSelected(focus), [focus]);
  return <section className="control-card"><h2>{t("review.pending")}</h2>
    {approvals.length === 0 && <p className="control-muted">{t("review.none")}</p>}
    <div className="control-table-wrap" tabIndex={0}><table className="control-table"><thead><tr><th>{t("ctl.col.project")}</th><th>{t("inbox.col.item")}</th><th>{t("inbox.col.action")}</th><th /></tr></thead>
      <tbody>{approvals.map((item) => {
        const action = inboxAction(item.open, item.target, import.meta.env.BASE_URL, t);
        return <tr key={item.id}><td>{item.project}</td><td>{item.item}</td><td><InboxNeeds item={item} /></td><td>
          {action.kind === "link" && <a href={action.href}>{action.label}</a>}
          {action.kind === "in-console" && <button className="control-button" type="button" onClick={() => setSelected(action.approvalId)}>{t("review.open")}</button>}
        </td></tr>;
      })}</tbody></table></div>
    {selected && <ApprovalReview key={selected} auth={auth} approvalId={selected} pairingOffered={pairingOffered} onSessionLost={onSessionLost} />}
  </section>;
}

function ApprovalReview({ auth, approvalId, pairingOffered = false, onSessionLost }: WriteProps & { approvalId: string }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const [approval, setApproval] = useState<ControlApproval | null>(null);
  const [notice, setNotice] = useState<Message | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const usable = hasControlAuth(auth);
  useEffect(() => {
    if (!usable) return;
    let current = true;  // a late answer for an earlier selection, token or session is dropped
    getApproval(auth, approvalId).then((result) => { if (current) setApproval(result.approval); })
      .catch((error) => {
        if (!current) return;
        setNotice(message((translate) => controlFailure(error, translate)));
        if (isSessionLost(error)) onSessionLost?.(error);
      });
    return () => { current = false; };
  }, [auth, usable, approvalId, onSessionLost]);
  if (!usable) {
    return <p className="control-muted">{t(pairingOffered ? "review.needAuth.pairing" : "review.needAuth.token", { id: approvalId })}</p>;
  }
  if (!approval) return <p className="control-muted" role="status">{notice ? notice.render(t) : t("review.loading", { id: approvalId })}</p>;
  async function decide(verb: ApprovalVerb): Promise<void> {
    if (!approval || !window.confirm(decisionPrompt(approval, verb, auth, t))) return;
    setBusy(true);
    try {
      const result = await decideApproval(auth, approval, verb, reason);
      setApproval(result.approval);
      setNotice(message((translate) => translate("review.recorded", { status: statusText(translate, result.approval.status) })));
    } catch (error) {
      setNotice(message((translate) => translate("review.failed", { reason: controlFailure(error, translate) })));
      if (isSessionLost(error)) onSessionLost?.(error);  // read the session again; never resend the decision
    } finally {
      setBusy(false);
    }
  }
  const pending = approval.status === "PENDING";
  return <div className="control-review" aria-label={t("review.title", { id: approval.id })}>
    <h3>{t("review.title", { id: approval.id })}</h3>
    <dl className="control-details">
      <div><dt>{t("ctl.col.status")}</dt><dd><StatusLabel value={approval.status} /></dd></div>
      <div><dt>{t("ctl.col.project")}</dt><dd>{approval.project_id}</dd></div>
      <div><dt>{t("review.version")}</dt><dd>{String(approval.version)}</dd></div>
      <div><dt>{t("review.authorizes")}</dt><dd>{describeSubject(approval, t).map((line) => <div key={line}>{line}</div>)}</dd></div>
      <div><dt>{t("review.summary")}</dt><dd>{approval.proposal_summary || "—"}</dd></div>
      <div><dt>{t("review.expires")}</dt><dd>{formatDate(approval.expires_at ?? undefined)}</dd></div>
    </dl>
    {pending && <><label>{t("review.reason")}<input className="control-input" maxLength={1000} value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      <div className="control-row">
        <button className="control-button" type="button" disabled={busy} onClick={() => void decide("approve")}>{t("review.approve")}</button>
        <button className="control-button" type="button" disabled={busy} onClick={() => void decide("reject")}>{t("review.reject")}</button>
        <button className="control-button" type="button" disabled={busy} onClick={() => void decide("revise")}>{t("review.revise")}</button>
      </div></>}
    {notice && <p role="status">{notice.render(t)}</p>}
    <p className="control-muted"><RichText text={t("review.remoteOnly")} parts={{
      console: <a href={pageHref("remote", import.meta.env.BASE_URL, { view: "actions" })}>{t("remoteConsole")}</a> }} /></p>
  </div>;
}
