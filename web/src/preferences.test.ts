// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import { DEFAULT_PREFERENCES, loadPreferences, parsePreferences, PREFERENCES_KEY, savePreferences } from "./preferences";

function memory(): Pick<Storage, "getItem" | "setItem"> & { values: Map<string, string> } {
  const values = new Map<string, string>();
  return { values, getItem: (key) => values.get(key) ?? null, setItem: (key, value) => { values.set(key, value); } };
}

describe("display preferences", () => {
  it("keeps language and theme under one key and nothing else", () => {
    const store = memory();
    expect(savePreferences({ theme: "light" }, store)).toBe(true);
    savePreferences({ locale: "en" }, store);
    expect(loadPreferences(store)).toEqual({ locale: "en", theme: "light" });
    expect([...store.values.keys()]).toEqual([PREFERENCES_KEY]);
  });

  it("falls back to the defaults for damaged or unknown values", () => {
    for (const raw of [null, "{", "[]", "3", '{"locale":"xx","theme":"pink"}']) expect(parsePreferences(raw)).toEqual(DEFAULT_PREFERENCES);
  });

  it("says when the browser does not allow storage", () => {
    const blocked = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
    expect(savePreferences({ theme: "light" }, blocked)).toBe(false);
    expect(loadPreferences(blocked)).toEqual(DEFAULT_PREFERENCES);
    expect(savePreferences({ theme: "light" }, null)).toBe(false);
  });
});
