// SPDX-License-Identifier: AGPL-3.0-only
// The display preferences this browser keeps: language, theme, and that the first steps were hidden. They are the only
// things the pages write to browser storage. Tokens, sessions, pairing codes and project data are never stored here.
export type Theme = "dark" | "light" | "system";
export type Preferences = { locale: "zh-TW" | "en"; theme: Theme; firstSteps?: "hidden" };

export const PREFERENCES_KEY = "pados.preferences.v1";
export const DEFAULT_PREFERENCES: Preferences = { locale: "zh-TW", theme: "dark" };
export const THEMES: readonly Theme[] = ["dark", "light", "system"];

type Store = Pick<Storage, "getItem" | "setItem">;

function browserStore(): Store | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null; // storage is blocked in this browser: the choice then lasts until the page is closed
  }
}

export function parsePreferences(raw: string | null): Preferences {
  let value: unknown = null;
  try {
    value = raw ? JSON.parse(raw) : null;
  } catch {
    value = null;
  }
  const found = typeof value === "object" && value !== null ? value as Record<string, unknown> : {};
  return {
    locale: found.locale === "en" || found.locale === "zh-TW" ? found.locale : DEFAULT_PREFERENCES.locale,
    theme: THEMES.find((theme) => theme === found.theme) ?? DEFAULT_PREFERENCES.theme,
    ...(found.firstSteps === "hidden" ? { firstSteps: "hidden" as const } : {}),
  };
}

export function loadPreferences(store: Store | null = browserStore()): Preferences {
  try {
    return parsePreferences(store?.getItem(PREFERENCES_KEY) ?? null);
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

/** Save one or more; answers whether the browser really kept it. */
export function savePreferences(change: Partial<Preferences>, store: Store | null = browserStore()): boolean {
  try {
    if (!store) return false;
    store.setItem(PREFERENCES_KEY, JSON.stringify({ ...loadPreferences(store), ...change }));
    return true;
  } catch {
    return false;
  }
}

export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
  root.dataset.theme = theme;
}
