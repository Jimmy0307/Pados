// SPDX-License-Identifier: AGPL-3.0-only
// Adding, editing and removing a provider connection. Adding and removing need the control token, because a new endpoint is a
// new place where project text may go. A new connection is off and no model behind it is usable until it was measured
// and a person authorized it.
import { useState, type FormEvent, type ReactElement } from "react";
import { AskFirst } from "./ask-first";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { HttpError } from "./http";
import { useT, type MessageKey } from "./i18n";
import { removeProvider, updateProvider, type Provider, type ProviderKind, type ProviderSettings, type ProviderUpdate, type ProviderUse } from "./providers-api";
import { CLASSIFICATIONS, REQUIREMENTS, formFrom, onAnotherComputer, updateFrom, type ProviderForm } from "./providers-view";
import { Completed, Failed } from "./product-ui";

export const ADDABLE_KINDS = ["ollama", "llama_cpp_native", "openai_compatible", "enterprise_gateway"] as const;
const PROVIDER_ID = /^[a-z0-9][a-z0-9_.-]{0,39}$/;
const START: Omit<ProviderSettings, "provider_id" | "kind"> = {
  display_name: "", enabled: false, endpoint: null, contract_path: null, timeout_seconds: 120, context_window: null,
  capability_requirement: null, project_ids: ["*"], max_classification: "INTERNAL",
  limits: { max_concurrent_calls: 1, max_output_tokens: 1024 }, auth_env: null, artifact_root: null, launch: null,
};

export function AddProvider({ auth, taken, revision, onChanged }: { auth: ControlAuth; taken: string[]; revision: number; onChanged: () => void }): ReactElement | null {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [providerId, setProviderId] = useState("");
  const [kind, setKind] = useState<ProviderKind>("llama_cpp_native");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [problem, setProblem] = useState<MessageKey | null>(null);
  const [created, setCreated] = useState("");
  if (!isOperatorAuth(auth)) return null;
  async function create(update: ProviderUpdate): Promise<void> {
    const id = providerId.trim();
    const refused = !PROVIDER_ID.test(id) ? "providers.add.idInvalid" : taken.includes(id) ? "providers.add.exists" : null;
    setProblem(refused);
    if (refused) return;
    setBusy(true);
    setError(null);
    try {
      await updateProvider(auth, id, { ...update, display_name: update.display_name || id }, revision);
      setCreated(id);
      setOpen(false);
      setProviderId("");
      onChanged();
    } catch (failure) { setError(failure); } finally { setBusy(false); }
  }
  return <section className="control-card product-section" data-testid="provider-add">
    <button className="control-button" type="button" aria-expanded={open} onClick={() => { setOpen(!open); setCreated(""); }}>{t("providers.add")}</button>
    {created && <Completed message={t("providers.add.created", { id: created })} />}
    {open && <><div className="provider-form">
      <label>{t("providers.add.id")}<input className="control-input" name="provider-id" autoComplete="off" maxLength={40} value={providerId} onChange={(event) => setProviderId(event.target.value)} /></label>
      <label>{t("providers.add.kind")}<select className="control-input" name="provider-kind" value={kind} onChange={(event) => setKind(event.target.value as ProviderKind)}>
        {ADDABLE_KINDS.map((item) => <option key={item} value={item}>{t(`providers.kind.${item}`)}</option>)}</select></label></div>
      {problem && <p className="control-error" role="alert">{t(problem)}</p>}
      <ProviderFields key={kind} kind={kind} settings={{ ...START, provider_id: "", kind }} submitLabel="providers.add.create" busy={busy} onSubmit={(update) => void create(update)} /></>}
    {Boolean(error) && <Failed error={error} />}
  </section>;
}

/** What still uses the provider, from a refused removal. */
export function usesFrom(error: unknown): ProviderUse[] {
  const detail = error instanceof HttpError ? error.detail as { uses?: ProviderUse[] } | null | undefined : null;
  return Array.isArray(detail?.uses) ? detail.uses : [];
}

export function RemoveProvider({ auth, provider, revision, onChanged }: { auth: ControlAuth; provider: Provider; revision: number; onChanged: () => void }): ReactElement | null {
  const t = useT();
  const [attempt, setAttempt] = useState(0);  // a refused removal closes the question
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!isOperatorAuth(auth) || provider.source !== "setup") return null;
  async function removeIt(): Promise<void> {
    setBusy(true);
    setError(null);
    try { await removeProvider(auth, provider.provider_id, revision); onChanged(); }
    catch (failure) { setError(failure); setAttempt((now) => now + 1); } finally { setBusy(false); }
  }
  const uses = usesFrom(error);
  return <div data-testid="provider-remove">
    <AskFirst key={attempt} label={t("providers.remove")} question={t("providers.remove.confirm", { name: provider.display_name })} yes={t("providers.remove.yes")} no={t("providers.remove.no")} busy={busy} onConfirm={() => void removeIt()} />
    {Boolean(error) && !uses.length && <Failed error={error} />}
    {uses.length > 0 && <div className="product-state product-state-blocked" role="alert" data-code="PROVIDER_IN_USE"><span>{t("providers.remove.inUse")}</span><ul className="chat-list">{uses.map((use) => <li key={`${use.kind}${use.name}`}>
      {t(`providers.use.${use.kind}`)}: {use.name} {use.command && <code>{use.command}</code>}</li>)}</ul></div>}
  </div>;
}

export function ProviderFields({ kind, settings, submitLabel, onSubmit, busy }: { kind: ProviderKind; settings: ProviderSettings; submitLabel: MessageKey; onSubmit: (update: ProviderUpdate) => void; busy: boolean }): ReactElement {
  const t = useT();
  const [form, setForm] = useState<ProviderForm>(() => formFrom(settings));
  const [problem, setProblem] = useState<MessageKey | null>(null);
  const gateway = kind === "enterprise_gateway";
  const launched = Boolean(settings.launch);
  const field = (name: keyof ProviderForm) => ({ name, value: form[name], onChange: (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value }) });
  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const result = updateFrom(kind, form);
    if ("error" in result) {
      setProblem(result.error);
      return;
    }
    setProblem(null);
    onSubmit(result.update);
  }
  return <form className="provider-form" onSubmit={submit} aria-label={t(submitLabel)}>
    <p className="control-muted">{t("providers.form.help")}</p>
    <label>{t("providers.form.displayName")}<input className="control-input" {...field("display_name")} /></label>
    {gateway ? <label>{t("providers.form.contractPath")}<input className="control-input" {...field("contract_path")} /></label>
      : <label>{t("providers.form.endpoint")}<input className="control-input" readOnly={launched} {...field("endpoint")} />{launched && <small>{t("providers.launchTerminal")}</small>}</label>}
    {!gateway && onAnotherComputer(form.endpoint) && <p className="work-note" role="status" data-testid="provider-not-callable">{t("providers.notCallable")}</p>}
    {kind === "llama_cpp_native" && <label>{t("providers.form.artifactRoot")}<input className="control-input" {...field("artifact_root")} /></label>}
    {kind === "llama_cpp_native" && !launched && <label>{t("providers.form.projector")}<input className="control-input" {...field("projector")} /><small>{t("providers.form.projector.help")}</small></label>}
    {kind === "openai_compatible" && <label>{t("providers.form.imageModel")}<input className="control-input" maxLength={160} {...field("image_model")} /><small>{t("providers.form.imageModel.help")}</small></label>}
    <label>{t("providers.form.timeout")}<input className="control-input" inputMode="numeric" {...field("timeout_seconds")} /></label>
    <label>{t("providers.form.context")}<input className="control-input" inputMode="numeric" {...field("context_window")} /></label>
    <label>{t("providers.form.requirement")}<select className="control-input" {...field("capability_requirement")}>
      <option value="">{t("providers.form.requirement.none")}</option>{REQUIREMENTS.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
    <label>{t("providers.form.projects")}<input className="control-input" {...field("project_ids")} /></label>
    <label>{t("providers.form.classification")}<select className="control-input" {...field("max_classification")}>
      {CLASSIFICATIONS.filter((item) => !gateway || item !== "RESTRICTED").map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
    <label>{t("providers.form.concurrency")}<input className="control-input" inputMode="numeric" {...field("max_concurrent_calls")} /></label>
    <label>{t("providers.form.maxOutput")}<input className="control-input" inputMode="numeric" {...field("max_output_tokens")} /></label>
    {!gateway && <label>{t("providers.form.authEnv")}<input className="control-input" autoComplete="off" {...field("auth_env")} /></label>}
    {problem && <p className="control-error" role="alert" data-testid="form-problem">{t(problem)}</p>}
    <button className="control-button" type="submit" disabled={busy}>{t(submitLabel)}</button>
  </form>;
}
