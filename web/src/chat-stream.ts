// SPDX-License-Identifier: AGPL-3.0-only
// Follows the answer that is being written, and reconnects at the offset the page has. Leaving the page closes only
// the view: the server goes on answering and saving.
import { useCallback, useEffect, useRef, useState } from "react";
import { followAnswer, type ChatMessage, type StreamEvent } from "./chat-api";
import type { ControlAuth } from "./control-auth";

export type Link = "OK" | "RECONNECTING" | "LOST";
export const MAX_RECONNECTS = 5;
const RECONNECT_MS = 1000;

const wait = (ms: number, signal: AbortSignal) => new Promise<void>((resolve) => {
  const timer = setTimeout(resolve, ms);
  signal.addEventListener("abort", () => { clearTimeout(timer); resolve(); }, { once: true });
});

/** Follow one answer to its end. ``length`` reads how much text the page has now. Any event resets the retry count. */
export async function followToEnd(auth: ControlAuth, messageId: string, length: () => number, signal: AbortSignal,
                                  onEvent: (event: StreamEvent) => void, onLink: (link: Link) => void,
                                  follow: typeof followAnswer = followAnswer, pause: number = RECONNECT_MS): Promise<void> {
  let failures = 0;
  let finished = false;
  while (!finished && !signal.aborted) {
    try {
      await follow(auth, messageId, length(), signal, (event) => {
        failures = 0;
        onLink("OK");
        finished = finished || event.type === "done";
        onEvent(event);
      });
    } catch {
      failures += 1;  // an unreachable server and a refused stream both end in LOST, where the page offers a reload
    }
    if (finished || signal.aborted) return;
    if (failures > MAX_RECONNECTS) { onLink("LOST"); return; }
    if (failures) onLink("RECONNECTING");
    await wait(failures ? pause * failures : 0, signal);
  }
}

export function useAnswerStream(auth: ControlAuth, active: ChatMessage | null, onEvent: (event: StreamEvent) => void): { link: Link; again: () => void } {
  const [link, setLink] = useState<Link>("OK");
  const [attempt, setAttempt] = useState(0);
  const latest = useRef({ length: 0, onEvent });
  latest.current = { length: active?.length ?? 0, onEvent };
  const messageId = active?.id ?? "";
  useEffect(() => {
    setLink("OK");
    if (!messageId) return;
    const abort = new AbortController();
    let offset = latest.current.length;
    void followToEnd(auth, messageId, () => offset, abort.signal, (event) => {
      if (abort.signal.aborted) return;
      if (event.type === "text") offset = event.next;
      latest.current.onEvent(event);
    }, (next) => { if (!abort.signal.aborted) setLink(next); });
    return () => abort.abort();
  }, [auth, messageId, attempt]);
  return { link, again: useCallback(() => setAttempt((value) => value + 1), []) };
}
