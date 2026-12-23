// SPDX-License-Identifier: AGPL-3.0-only
// The page's locale: a kept preference of this browser (../preferences.ts), mirrored to <html lang>, and changed by one
// switch per page or on the settings page. RichText fills a message's {placeholders} with elements (a command, a link) in either word order.
import { createContext, Fragment, useCallback, useContext, useEffect, useState, type ReactElement, type ReactNode } from "react";
import { formatDate } from "../api";
import { LocaleContext, type Locale } from "../i18n";
import { applyTheme, loadPreferences, savePreferences } from "../preferences";

/** Changes the page's locale from inside a page (the settings page). */
export const SetLocaleContext = createContext<(locale: Locale) => void>(() => undefined);

/** <html lang> is set before the page is drawn: dates (api.ts formatDate) are written in that language. */
function written(locale: Locale): Locale {
  document.documentElement.lang = locale;
  return locale;
}

export function usePageLocale(): [Locale, (locale: Locale) => void] {
  const [locale, setLocale] = useState<Locale>(() => written(loadPreferences().locale));
  useEffect(() => { applyTheme(loadPreferences().theme); }, []);
  const change = useCallback((next: Locale): void => { setLocale(written(next)); savePreferences({ locale: next }); }, []);
  return [locale, change];
}

/** ``formatDate`` in the page's language. */
export function useFormatDate(): (value?: string) => string {
  const locale = useContext(LocaleContext);
  return (value) => formatDate(value, locale);
}

/** Names the other language in that language, so it can be found by someone who cannot read the current one. */
export function LocaleSwitch({ locale, onChange }: { locale: Locale; onChange: (locale: Locale) => void }): ReactElement {
  const next: Locale = locale === "zh-TW" ? "en" : "zh-TW";
  return <button className="locale-switch" type="button" lang={next} onClick={() => onChange(next)}>{next === "en" ? "English" : "中文"}</button>;
}

export function RichText({ text, parts }: { text: string; parts: Record<string, ReactNode> }): ReactElement {
  return <>{text.split(/(\{\w+\})/).map((piece, index) => {
    const name = /^\{(\w+)\}$/.exec(piece)?.[1];
    return <Fragment key={index}>{name !== undefined && name in parts ? parts[name] : piece}</Fragment>;
  })}</>;
}
