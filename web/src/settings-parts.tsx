// SPDX-License-Identifier: AGPL-3.0-only
// The contents of the settings sections: this browser's display choices, and the settings of this PADOS with their source.
import { useContext, useState, type FormEvent, type ReactElement } from "react";
import { isOperatorAuth } from "./control-auth";
import { LocaleContext, useT, type Locale } from "./i18n";
import { SetLocaleContext } from "./i18n/page-locale";
import { applyTheme, loadPreferences, savePreferences, THEMES, type Theme } from "./preferences";
import type { SettingsContext } from "./settings-sections";
import { changeSetting } from "./work-api";
import type { SettingRow } from "./work-types";
import { codeText, useAction, WorkFailed } from "./work-ui";

export function DisplaySection(): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const setLocale = useContext(SetLocaleContext);
  const [theme, setTheme] = useState<Theme>(() => loadPreferences().theme);
  const [kept, setKept] = useState(true);
  const choose = (next: Theme): void => { setTheme(next); applyTheme(next); setKept(savePreferences({ theme: next })); };
  return <div className="work-fields">
    <label className="work-field">{t("settings.language")}<select className="control-input" name="language" value={locale} onChange={(event) => setLocale(event.target.value as Locale)}>
      <option value="zh-TW" lang="zh-TW">繁體中文</option><option value="en" lang="en">English</option></select></label>
    <label className="work-field">{t("settings.theme")}<select className="control-input" name="theme" value={theme} onChange={(event) => choose(event.target.value as Theme)}>
      {THEMES.map((item) => <option key={item} value={item}>{t(`settings.theme.${item}`)}</option>)}</select></label>
    {!kept && <p className="work-note" role="status">{t("settings.notKept")}</p>}
  </div>;
}

export function settingText(value: SettingRow["value"]): string {
  return value === null || value === "" ? "—" : String(value);
}

type StoredSectionProps = { id: string; context: SettingsContext };

export function StoredSection({ id, context }: StoredSectionProps): ReactElement {
  const t = useT();
  const rows = context.view?.sections.find((section) => section.id === id)?.settings ?? [];
  if (!rows.length) return <p className="control-muted">{t("settings.unavailable")}</p>;
  return <div className="work-settings">{rows.map((row) => <SettingLine key={row.key} row={row} context={context} />)}</div>;
}

function SettingLine({ row, context }: { row: SettingRow; context: SettingsContext }): ReactElement {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const operator = isOperatorAuth(context.auth);
  return <div className="work-setting" data-testid={`setting-${row.key}`}>
    <div><strong>{codeText(t, "setting", row.key)}</strong><small className="control-muted"><code>{row.key}</code></small></div>
    <div><span data-testid="setting-value">{codeText(t, "settings.value", settingText(row.value))}</span><small className="control-muted">{t(`settings.source.${row.source}`)}</small>
      {row.after_restart !== null && <small className="work-note">{t("settings.afterRestart", { value: settingText(row.after_restart) })}</small>}</div>
    {row.editable && !editing && <button className="control-button" type="button" disabled={!operator} title={operator ? undefined : t("settings.needsToken")} aria-label={t("settings.changeNamed", { name: codeText(t, "setting", row.key) })} onClick={() => setEditing(true)}>{t("settings.change")}</button>}
    {editing && <SettingForm row={row} context={context} onClose={() => setEditing(false)} />}
  </div>;
}

function SettingForm({ row, context, onClose }: { row: SettingRow; context: SettingsContext; onClose: () => void }): ReactElement {
  const t = useT();
  const action = useAction(context.onSessionLost);
  const [value, setValue] = useState(settingText(row.after_restart ?? row.value));
  const save = (next: string | null): void => {
    const view = context.view;
    if (view) void action.run(async () => { context.onView(await changeSetting(context.auth, row.key, next, view.revision)); }).then((done) => { if (done) onClose(); });
  };
  const submit = (event: FormEvent): void => { event.preventDefault(); save(value); };
  return <form className="work-setting-form" onSubmit={submit}>
    <label className="work-field">{t("settings.newValue")}{row.choices
      ? <select className="control-input" name="setting-value" value={value} onChange={(event) => setValue(event.target.value)}>{row.choices.map((choice) => <option key={choice}>{choice}</option>)}</select>
      : <input className="control-input" name="setting-value" inputMode="numeric" value={value} onChange={(event) => setValue(event.target.value)} />}
      {row.minimum !== null && row.maximum !== null && <small className="control-muted">{t("settings.range", { low: row.minimum, high: row.maximum })}</small>}</label>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); context.onReload(); }} />}
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={action.busy}>{t("work.save")}</button>
      {row.source === "OWNER_SETTINGS" && <button className="control-button" type="button" disabled={action.busy} onClick={() => save(null)}>{t("settings.reset")}</button>}
      <button className="control-button" type="button" onClick={onClose}>{t("work.cancel")}</button></div>
  </form>;
}
