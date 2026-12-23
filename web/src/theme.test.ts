// SPDX-License-Identifier: AGPL-3.0-only
// WCAG AA, measured on the colours themselves: text 4.5:1 and the edges of controls 3:1, in both themes.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = (name: string): string => readFileSync(new URL(`./${name}.css`, import.meta.url), "utf8");
const [remote, styles, tokens, work, shell, planning] = ["remote", "styles", "tokens", "work", "shell", "planning"].map(css);

type Pair = { light: string; dark: string };

function colours(sheet: string): Map<string, Pair> {
  const found = new Map<string, Pair>();
  for (const [, name, light, dark] of sheet.matchAll(/--([a-z-]+): light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)/g)) found.set(name, { light, dark });
  for (const [, name, one] of sheet.matchAll(/--([a-z-]+): (#[0-9a-f]{6});/g)) found.set(name, { light: one, dark: one });
  return found;
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

function tooLow(sheet: string, fronts: readonly string[], backs: readonly string[], least: number): string[] {
  const all = colours(sheet);
  const side = (name: string, theme: keyof Pair): string => { const pair = all.get(name); if (!pair) throw new Error(name); return pair[theme]; };
  return (["light", "dark"] as const).flatMap((theme) => fronts.flatMap((front) => backs.flatMap((back) => {
    const ratio = contrast(side(front, theme), side(back, theme));
    return ratio < least ? [`${theme} ${front} on ${back}: ${ratio.toFixed(2)}`] : [];
  })));
}

describe("the Control Center's colours", () => {
  it("measures contrast as WCAG does", () => { expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 5); });
  it("carry text at 4.5:1 or more", () => {
    const backs = ["page", "surface", "inset", "panel", "raised"];
    expect(tooLow(tokens, ["text", "muted", "accent", "ok", "warn", "bad", "violet"], backs, 4.5)).toEqual([]);
    expect(tooLow(tokens, ["text"], ["selected", "info-bg", "bad-bg", "violet-bg"], 4.5)).toEqual([]);
    expect(tooLow(tokens, ["bad"], ["bad-bg"], 4.5)).toEqual([]);
    expect(tooLow(tokens, ["accent"], ["info-bg"], 4.5)).toEqual([]);
    expect(tooLow(tokens, ["violet"], ["violet-bg"], 4.5)).toEqual([]);
    expect(tooLow(tokens, ["on-accent"], ["accent-solid", "accent-hover"], 4.5)).toEqual([]);
    expect(tooLow(tokens, ["mark-text"], ["mark"], 4.5)).toEqual([]);
  });
  it("show the edges of controls and the focus ring at 3:1 or more", () => {
    expect(tooLow(tokens, ["line-strong", "accent-line"], ["page", "surface", "panel", "raised"], 3)).toEqual([]);
  });
  it("are all named: no colour is written into a rule", () => {
    expect(styles.length).toBeGreaterThan(10_000);
    for (const sheet of [styles, work, shell, planning]) expect(sheet.match(/#[0-9a-f]{3,8}\b|rgba?\(/gi) ?? []).toEqual([]);
  });
});

describe("the Remote console's colours", () => {
  it("carry text at 4.5:1 or more and show the edges of fields at 3:1", () => {
    expect(tooLow(remote, ["ink", "muted", "forest"], ["paper", "panel", "soft", "field"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["on-brand"], ["brand", "button", "button-hover", "approve", "reject"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["brand-muted"], ["brand"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["forest-dark"], ["tag", "notice"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["amber-ink"], ["amber-bg"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["rose-ink"], ["rose-bg"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["done-ink"], ["done-bg"], 4.5)).toEqual([]);
    expect(tooLow(remote, ["line-strong", "focus"], ["paper", "panel", "field"], 3)).toEqual([]);
  });
});
