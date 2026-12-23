// SPDX-License-Identifier: AGPL-3.0-only
// The idempotency key of one form. The same content sent again after a lost reply keeps its key, so the server does it
// once. Changed content is another request and gets another key, because the server refuses one key for two contents.
import { newKey } from "./product-flow";

export type RequestKey = { of: (content: unknown) => string; settle: () => void };

export function requestKey(prefix: string): RequestKey {
  let last: { content: string; key: string } | null = null;
  return {
    of: (content) => {
      const now = JSON.stringify(content);
      last = last?.content === now ? last : { content: now, key: newKey(prefix) };
      return last.key;
    },
    /** The request was accepted: the same words again are a new request. */
    settle: () => { last = null; },
  };
}
