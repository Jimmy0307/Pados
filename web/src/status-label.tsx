// SPDX-License-Identifier: AGPL-3.0-only
// A server code in words. The code itself stays in the tooltip and in ``data-code``, so a report can still name it.
import type { ReactElement } from "react";
import { hasMessage, useT, type Translate } from "./i18n";

export type StatusTone = "ok" | "warning" | "error" | "unknown";

/** The code as the catalogue spells it: ``pending human-authorization`` and ``PENDING_HUMAN_AUTHORIZATION`` are one. */
export function normalCode(value: string | null | undefined): string {
  return (value && value !== "—" ? value : "UNKNOWN").trim().toUpperCase().replace(/[\s-]+/g, "_");
}

/** The words for a status code; a code without words is named as another state, never shown raw. */
export function statusText(t: Translate, value: string | null | undefined): string {
  const key = `code.${normalCode(value)}`;
  return hasMessage(key) ? t(key) : t("code.other");
}

/** A name the server uses for a health check or a kept file, in words with the name in the tooltip; an unknown name stays as it is. */
export function NameLabel({ group, name }: { group: "check" | "file"; name: string }): ReactElement {
  const t = useT();
  const key = `${group}.${name}`;
  return hasMessage(key) ? <span title={name} data-code={name}>{t(key)}</span> : <span>{name}</span>;
}

/** What a step may do, in words (its id in the tooltip), or the id itself when it has none. */
export function CapabilityLabel({ id }: { id: string }): ReactElement {
  const t = useT();
  const key = `cap.${id}`;
  return hasMessage(key) ? <span title={id} data-code={id}>{t(key)}</span> : <code>{id}</code>;
}

/** For a name that need not be a status (an execution class, a level): its words, or the name itself when it has none. */
export function codeWords(t: Translate, value: string): string {
  const key = `code.${normalCode(value)}`;
  return hasMessage(key) ? t(key) : value;
}

export function eventText(t: Translate, value: string): string {
  const key = `event.${normalCode(value)}`;
  return hasMessage(key) ? t(key) : t("event.other");
}

const TONES: ReadonlyArray<readonly [StatusTone, RegExp]> = [
  ["error", /^(ERROR|FAIL|REJECT|CANCEL|BLOCK|TIMED_OUT|INVALID|NOT_READY|OVER_BUDGET|UNREADABLE|UNREACHABLE|UNAUTHORIZED|VERIFICATION_FAILED|CONFLICT|CRITICAL|CONFIG(?!URED$))/],
  ["unknown", /^(UN|NOT_|NO_|NONE|INACTIVE|DISABLED|OFFLINE|ARCHIVED|DRAFT|SKIPPED|SUPERSEDED)/],
  ["warning", /WAIT|PENDING|PAUSE|REVISION|REVISE|RUNNING|ROUT|QUEUED|DEGRADED|WARNING|STALE|AT_RISK|EXPIRED|NEAR_BUDGET|PARTIAL|REFUSED|ATTENTION|HIGH/],
  ["ok", /COMPLETE|PASS|APPROVE|SUCCEEDED|ACCEPTED|READY|VERIFIED|ACTIVE|^OK$|ALIVE|HEALTHY|ONLINE|AVAILABLE|CONFIGURED|PUBLISHED|AUTHORIZED|WITHIN_BUDGET|MEASURED|REPORTED|CURRENT|ACHIEVED|CONFIRMED|RESOLVED|BOUND|CLEAN|^DONE$/],
];

export function statusTone(value: string | null | undefined): StatusTone {
  const code = normalCode(value);
  return TONES.find(([, pattern]) => pattern.test(code))?.[0] ?? "unknown";
}

type StatusLabelProps = { value: string | null | undefined; tone?: StatusTone };

export function StatusLabel({ value, tone }: StatusLabelProps): ReactElement {
  const t = useT();
  const code = normalCode(value);
  return <span className={`control-status control-status-${tone ?? statusTone(code)}`} data-code={code} title={code}>{statusText(t, code)}</span>;
}

export function EventName({ value }: { value: string }): ReactElement {
  const t = useT();
  return <span data-code={value} title={value}>{eventText(t, value)}</span>;
}

const CODE = /^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$/;

/** Text of the server that may be a sentence or a bare code: a known code is put into words; a sentence, and a
 * code without words, stay as they are. */
export function ServerText({ value }: { value: string }): ReactElement {
  const t = useT();
  if (!CODE.test(value)) return <>{value}</>;
  const known = [`error.${value}`, `code.${value}`, `event.${value}`].find(hasMessage);
  return known ? <span data-code={value} title={value}>{t(known)}</span> : <code>{value}</code>;
}

/** The state of a computer that was checked. A check that is too old says nothing about now, whatever it found. */
export function checkedState(node: { state: string; stale: boolean }): string {
  return node.stale ? "UNKNOWN" : node.state;
}

/** The words alone, for a place that has its own look (the Remote console's tags). */
export function Tagged({ value }: { value: string | null | undefined }): ReactElement {
  const t = useT();
  const code = normalCode(value);
  return <span data-code={code} title={code}>{statusText(t, code)}</span>;
}
