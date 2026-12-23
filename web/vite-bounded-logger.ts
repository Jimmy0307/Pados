// SPDX-License-Identifier: AGPL-3.0-only
// Vite's logger with a limit on how much one run may print. Errors get a reserve of their own, so that a flood of
// proxy warnings cannot hide the error that explains a failure.
import { createLogger, type Logger } from "vite";

const LIMIT_BYTES = 4 * 1024 * 1024;
const ERROR_RESERVE_BYTES = 1024 * 1024;

export function boundedLogger(base: Logger = createLogger(), limit = LIMIT_BYTES, reserve = ERROR_RESERVE_BYTES): Logger {
  let used = 0;
  let announced = false;
  const allowed = (message: string, maximum: number): boolean => {
    const size = Buffer.byteLength(message);
    if (used + size <= maximum) {
      used += size;
      return true;
    }
    if (!announced) {
      announced = true;
      base.warn(`Log limit of ${limit} bytes reached: from here on only errors are printed. Restart to print again.`);
    }
    return false;
  };
  return {
    ...base,
    get hasWarned() { return base.hasWarned; },
    set hasWarned(value: boolean) { base.hasWarned = value; },
    info: (message, options) => { if (allowed(message, limit)) base.info(message, options); },
    warn: (message, options) => { if (allowed(message, limit)) base.warn(message, options); },
    warnOnce: (message, options) => { if (allowed(message, limit)) base.warnOnce(message, options); },
    error: (message, options) => { if (allowed(message, limit + reserve)) base.error(message, options); },
  };
}
