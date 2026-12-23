// SPDX-License-Identifier: AGPL-3.0-only
// Adding an OpenAI-compatible cloud API without writing a contract file. The form takes the NAME of the environment
// variable with the key and never the key. The new connection is off, and nothing is contacted.
import { useState, type FormEvent, type ReactElement } from "react";
import { createCloudApi, type CloudApi } from "./ai-options-api";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT, type MessageKey } from "./i18n";
import { Completed, Failed } from "./product-ui";

type Form = { id: string; name: string; url: string; env: string; context: string; output: string; field: CloudApi["output_field"]; temperature: boolean; level: CloudApi["max_classification"] };
const OUTPUT_FIELDS: Form["field"][] = ["max_tokens", "max_completion_tokens"];
const LEVELS: Form["level"][] = ["PUBLIC", "INTERNAL"];
const START: Form = { id: "", name: "", url: "", env: "", context: "", output: "1024", field: "max_tokens", temperature: true, level: "PUBLIC" };
const whole = (value: string, least: number, most: number): number | null => /^\d{1,7}$/.test(value.trim()) && Number(value) >= least && Number(value) <= most ? Number(value) : null;

/** What the form describes, or the message for its first mistake. */
export function cloudApiFrom(form: Form, taken: string[]): { api: CloudApi } | { problem: MessageKey } {
  const id = form.id.trim();
  if (!/^[a-z0-9][a-z0-9_.-]{0,39}$/.test(id)) return { problem: "providers.add.idInvalid" };
  if (taken.includes(id)) return { problem: "providers.add.exists" };
  if (!/^https:\/\/[^\s@?#]+$/.test(form.url.trim())) return { problem: "error.PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS" };
  if (!/^[A-Z][A-Z0-9_]{1,63}$/.test(form.env.trim())) return { problem: "error.PROVIDER_AUTH_ENV_NAME_INVALID" };
  const context = whole(form.context, 1024, 2_000_000);
  const output = whole(form.output, 1, 32_768);
  if (context === null || output === null) return { problem: "cloudApi.numbers" };
  return { api: { provider_id: id, display_name: form.name.trim() || id, base_url: form.url.trim(), auth_env: form.env.trim(), context_tokens: context,
    max_output_tokens: output, output_field: form.field, send_temperature: form.temperature, max_classification: form.level } };
}

export function AddCloudApi({ auth, taken, revision, onChanged }: { auth: ControlAuth; taken: string[]; revision: number; onChanged: () => void }): ReactElement | null {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState<Form>(START);
  const [problem, setProblem] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [created, setCreated] = useState("");
  if (!isOperatorAuth(auth)) return null;
  const text = (name: "id" | "name" | "url" | "env" | "context" | "output") => ({ className: "control-input", name: `cloud-${name}`, autoComplete: "off", value: form[name], onChange: (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value }) });
  async function submit(event: FormEvent): Promise<void> {
    event.preventDefault();
    const result = cloudApiFrom(form, taken);
    setProblem("problem" in result ? result.problem : null);
    if ("problem" in result) return;
    setBusy(true);
    setError(null);
    try { await createCloudApi(auth, result.api, revision); setCreated(result.api.provider_id); setForm(START); setOpen(false); onChanged(); }
    catch (failure) { setError(failure); } finally { setBusy(false); }
  }
  return <section className="control-card product-section" data-testid="cloud-api">
    <button className="control-button" type="button" aria-expanded={open} onClick={() => { setOpen(!open); setCreated(""); }}>{t("cloudApi.open")}</button>
    {created && <Completed message={t("cloudApi.created", { id: created })} />}
    {open && <><p className="control-muted">{t("cloudApi.detail")}</p><form className="provider-form" onSubmit={(event) => void submit(event)} aria-label={t("cloudApi.open")}>
      <label>{t("providers.add.id")}<input maxLength={40} {...text("id")} /></label>
      <label>{t("providers.form.displayName")}<input maxLength={80} {...text("name")} /></label>
      <label>{t("cloudApi.url")}<input inputMode="url" {...text("url")} /><small>{t("cloudApi.url.help")}</small></label>
      <label>{t("cloudApi.env")}<input {...text("env")} /><small>{t("cloudApi.env.help")}</small></label>
      <label>{t("cloudApi.context")}<input inputMode="numeric" {...text("context")} /></label>
      <label>{t("providers.form.maxOutput")}<input inputMode="numeric" {...text("output")} /></label>
      <label>{t("cloudApi.field")}<select className="control-input" name="cloud-field" value={form.field} onChange={(event) => setForm({ ...form, field: event.target.value as Form["field"] })}>
        {OUTPUT_FIELDS.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
      <label>{t("providers.form.classification")}<select className="control-input" name="cloud-level" value={form.level} onChange={(event) => setForm({ ...form, level: event.target.value as Form["level"] })}>
        {LEVELS.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
      <label className="chat-check"><input type="checkbox" checked={form.temperature} onChange={(event) => setForm({ ...form, temperature: event.target.checked })} /> {t("cloudApi.temperature")}</label>
      {problem && <p className="control-error" role="alert">{t(problem)}</p>}
      <button className="control-button" type="submit" disabled={busy}>{t("cloudApi.create")}</button></form></>}
    {Boolean(error) && <Failed error={error} />}
  </section>;
}
