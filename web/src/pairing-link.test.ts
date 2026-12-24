// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it, vi } from "vitest";
import { openedByPairingLink, takePairingCode } from "./pairing-link";

const at = (hash: string) => ({ hash, pathname: "/ui/operator.html", search: "?a=1" });

describe("the pairing link of the Start menu entry", () => {
  it("gives the code once and takes it out of the address", () => {
    const past = { replaceState: vi.fn() };
    expect(takePairingCode(at("#pair=abcde-fgh23"), past)).toBe("ABCDE-FGH23");
    expect(past.replaceState).toHaveBeenCalledWith(null, "", "/ui/operator.html?a=1");
  });
  it("leaves other addresses alone", () => {
    const past = { replaceState: vi.fn() };
    expect(takePairingCode(at("#work"), past)).toBe("");
    expect(past.replaceState).not.toHaveBeenCalled();
  });
  it("is recognized before the code is taken", () => {
    expect(openedByPairingLink(at("#pair=ABCDE-FGH23"))).toBe(true);
    expect(openedByPairingLink(at(""))).toBe(false);
  });
  it("drops an incomplete code but still cleans the address", () => {
    const past = { replaceState: vi.fn() };
    expect(takePairingCode(at("#pair=abc"), past)).toBe("");
    expect(past.replaceState).toHaveBeenCalledOnce();
  });
});
