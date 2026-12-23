// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import type { Logger } from "vite";
import { boundedLogger } from "../vite-bounded-logger";

function recorder(): { lines: string[]; logger: Logger } {
  const lines: string[] = [];
  const keep = (message: string): void => { lines.push(message); };
  return { lines, logger: { hasWarned: false, info: keep, warn: keep, warnOnce: keep, error: keep, clearScreen: () => undefined, hasErrorLogged: () => false } };
}

describe("boundedLogger", () => {
  it("stops after the limit, says so once, and still prints errors within their reserve", () => {
    const { lines, logger } = recorder();
    const bounded = boundedLogger(logger, 10, 10);
    bounded.info("12345");
    bounded.warn("12345");
    bounded.info("more");
    bounded.warn("more");
    bounded.error("error 1");
    bounded.error("error 2");
    expect(lines).toHaveLength(4);
    expect(lines[2]).toContain("Log limit");
    expect(lines[3]).toBe("error 1");
  });
});
