// SPDX-License-Identifier: AGPL-3.0-only
// The chart of the timeline: the names stand still at the left, the days scroll at the right. The drawing itself is hidden
// from screen readers, because the table view says the same in words.
import { useEffect, useRef, type ReactElement } from "react";
import { useT } from "./i18n";
import { arrowsOf, barOf, dayNumber, scaleOf, ticksOf, type Scale, type TimelineRow } from "./planning";
import type { PlanningPage } from "./planning-types";

const ROW = 34, HEAD = 28, BAR = 16;

export function RowName({ row, onOpen }: { row: TimelineRow; onOpen: (row: TimelineRow) => void }): ReactElement {
  const t = useT();
  const kind = <small className="control-muted">{t(`timeline.kind.${row.kind}`)}</small>;
  return <span className="timeline-name" style={{ paddingInlineStart: row.depth * 12 }}>{row.goalId ? <button className="link-button work-open" type="button" title={row.title} onClick={() => onOpen(row)}>{row.title}</button> : <span title={row.title}>◆ {row.title}</span>} {kind}</span>;
}

type TimelineChartProps = { page: PlanningPage; rows: readonly TimelineRow[]; today: string; onOpen: (row: TimelineRow) => void };

const barClass = (row: TimelineRow): string => ["tl-bar", `tl-${row.kind === "GOAL" ? "goal" : row.state.toLowerCase()}`, ...(row.overdue || row.conflicts.length ? ["tl-warn"] : [])].join(" ");

function Shape({ row, index, scale, width }: { row: TimelineRow; index: number; scale: Scale; width: number }): ReactElement {
  const { from, to } = barOf(row, scale);
  const middle = HEAD + index * ROW + ROW / 2;
  const tip = <title>{`${row.title}: ${row.start ?? "…"} → ${row.due ?? "…"}`}</title>;
  if (row.kind === "MILESTONE") { const x = (from + 0.5) * width; return <path className="tl-milestone" d={`M${x} ${middle - 9}L${x + 9} ${middle}L${x} ${middle + 9}L${x - 9} ${middle}Z`}>{tip}</path>; }
  return <rect className={barClass(row)} x={from * width} y={middle - BAR / 2} width={Math.max((to - from + 1) * width - 2, 4)} height={BAR} rx={4}>{tip}</rect>;
}

export function TimelineChart({ page, rows, today, onOpen }: TimelineChartProps): ReactElement {
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const scale = scaleOf(rows, today);
  const width = scale.days <= 45 ? 22 : scale.days <= 120 ? 10 : 4;
  const height = HEAD + rows.length * ROW;
  const now = (dayNumber(today) - scale.first + 0.5) * width;
  useEffect(() => { if (box.current) box.current.scrollLeft = Math.max(0, now - box.current.clientWidth / 3); }, [now]);
  const bend = (from: number, to: number): string => {
    const a = barOf(rows[from], scale), b = barOf(rows[to], scale);
    const x1 = (a.to + 1) * width - 2, x2 = b.from * width, y1 = HEAD + from * ROW + ROW / 2, y2 = HEAD + to * ROW + ROW / 2;
    return `M${x1} ${y1}h6V${(y1 + y2) / 2}H${x2 - 6}V${y2}h6`;
  };
  return <><div className="timeline-chart" data-testid="timeline-chart">
    <div className="timeline-names" style={{ paddingTop: HEAD }}>{rows.map((row) => <div key={row.id} className="timeline-label" style={{ height: ROW }}><RowName row={row} onOpen={onOpen} /></div>)}</div>
    <div className="timeline-scroll" ref={box} tabIndex={0} role="group" aria-label={t("timeline.scroll")}><svg width={scale.days * width} height={height} aria-hidden="true">
      {ticksOf(scale).map((tick) => <g key={tick.at}><line className="tl-grid" x1={tick.at * width} x2={tick.at * width} y1={HEAD - 6} y2={height} /><text className="tl-text" x={tick.at * width + 3} y={14}>{tick.label}</text></g>)}
      {rows.map((row, index) => <line key={row.id} className="tl-row" x1={0} x2={scale.days * width} y1={HEAD + (index + 1) * ROW} y2={HEAD + (index + 1) * ROW} />)}
      <line className="tl-today" x1={now} x2={now} y1={HEAD - 6} y2={height} />
      {arrowsOf(page, rows).map(({ from, to }) => <path key={`${from}-${to}`} className="tl-arrow" d={bend(from, to)} markerEnd="url(#tl-head)" />)}
      <defs><marker id="tl-head" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path className="tl-head" d="M0 0L7 3.5L0 7Z" /></marker></defs>
      {rows.map((row, index) => <Shape key={row.id} row={row} index={index} scale={scale} width={width} />)}
    </svg></div></div>
    <p className="control-muted timeline-legend"><span className="tl-key tl-key-today" /> {t("timeline.legend.today", { day: today })} <span className="tl-key tl-key-warn" /> {t("timeline.legend.warn")} <span aria-hidden="true">◆</span> {t("timeline.kind.MILESTONE")} <span aria-hidden="true">→</span> {t("timeline.legend.arrow")}</p></>;
}
