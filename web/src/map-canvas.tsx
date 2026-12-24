// SPDX-License-Identifier: AGPL-3.0-only
// The mind map canvas and the list with the same tree. The canvas scrolls (touch, wheel, scroll bars), a mouse drag moves
// it, buttons and Ctrl + wheel zoom, arrow keys walk the tree and Enter opens. The list is the alternative for a screen
// reader or a narrow screen. Both draw a bounded number of elements (map-view.ts).
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactElement, type RefObject } from "react";
import { useT, type MessageKey, type Translate } from "./i18n";
import { clampZoom, drawn, fitZoom, keyMove, linkPath, LIST_PAGE, ZOOM, type Link, type Viewport } from "./map-view";
import { Chip } from "./product-ui";
import { LAYOUT, edgePath, layoutTree, treeKey, visibleRows, type MapNode, type Text } from "./work-map";
import { statusText, Tagged } from "./status-label";

export type TreeProps = {
  root: MapNode; expanded: ReadonlySet<string>; selectedId: string | null; hits: ReadonlySet<string>; links?: readonly Link[];
  onSelect: (id: string) => void; /** The arrow keys; without it they select like a click. */ onWalk?: (id: string) => void; onToggle: (id: string) => void; onOpen?: (node: MapNode) => void;
};

export function textOf(t: Translate, text: Text): string {
  if ("text" in text) return text.text;
  const status = text.params?.status;  // a status inside a sentence is put into words like any other
  return t(text.key, typeof status === "string" ? { ...text.params, status: statusText(t, status) } : text.params);
}

function NodeLabel({ node }: { node: MapNode }): ReactElement {
  const t = useT();
  return <><small className="map-kind">{t(`map.kind.${node.kind}` as MessageKey)}</small><span className="map-title">{textOf(t, node.title)}</span></>;
}

const NO_LINKS: readonly Link[] = [];
const VIEW_STEP = 100; // the drawn part is worked out again only after the view moved this far

export function MindMap({ root, expanded, selectedId, hits, links = NO_LINKS, onSelect, onWalk = onSelect, onToggle, onOpen }: TreeProps): ReactElement {
  const t = useT();
  const canvas = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [view, setView] = useState<Viewport>({ left: 0, top: 0, width: 1200, height: 800 });
  const layout = useMemo(() => layoutTree(root, expanded), [root, expanded]);
  const shown = useMemo(() => drawn(layout, links, view, zoom, selectedId), [layout, links, view, zoom, selectedId]);
  const drag = useDrag(canvas);
  const zoomTo = useZoom(canvas, zoom, setZoom);
  const measure = (): void => {
    const box = canvas.current;
    if (!box) return;
    const step = (value: number): number => Math.floor(value / VIEW_STEP) * VIEW_STEP;
    const next = { left: step(box.scrollLeft), top: step(box.scrollTop), width: box.clientWidth + VIEW_STEP, height: box.clientHeight + VIEW_STEP };
    setView((now) => (JSON.stringify(now) === JSON.stringify(next) ? now : next));
  };
  useLayoutEffect(measure, [zoom, layout]);
  const byKey = useRef(false);
  useEffect(() => {
    if (!byKey.current) return;
    byKey.current = false;
    const button = [...(canvas.current?.querySelectorAll<HTMLElement>("[data-node-id]") ?? [])].find((item) => item.dataset.nodeId === selectedId)?.querySelector<HTMLElement>(".map-node-main");
    button?.focus({ preventScroll: true });
    button?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [selectedId]);
  const press = (event: KeyboardEvent): void => {
    if (event.ctrlKey || event.metaKey || event.altKey) return; // the browser's own shortcuts
    if (event.key === "+" || event.key === "=") { zoomTo(zoom * ZOOM.step); event.preventDefault(); return; }
    if (event.key === "-") { zoomTo(zoom / ZOOM.step); event.preventDefault(); return; }
    const move = keyMove(layout, selectedId, event.key);
    if (!event.key.startsWith("Arrow")) return;
    event.preventDefault();
    if (move && "select" in move) { byKey.current = true; onWalk(move.select); }
    if (move && "toggle" in move) onToggle(move.toggle);
  };
  return <>
    <div className="map-zoom" role="group" aria-label={t("map.zoom")}>
      <button type="button" className="control-button" aria-label={t("map.zoomOut")} disabled={zoom <= ZOOM.min} onClick={() => zoomTo(zoom / ZOOM.step)}>−</button>
      <button type="button" className="control-button" data-testid="map-zoom" aria-label={t("map.zoomReset", { percent: Math.round(zoom * 100) })} onClick={() => zoomTo(1)}>{Math.round(zoom * 100)}%</button>
      <button type="button" className="control-button" aria-label={t("map.zoomIn")} disabled={zoom >= ZOOM.max} onClick={() => zoomTo(zoom * ZOOM.step)}>+</button>
      <button type="button" className="control-button" onClick={() => zoomTo(fitZoom(layout, canvas.current?.clientWidth ?? 0, canvas.current?.clientHeight ?? 0))}>{t("map.fit")}</button>
      <small className="control-muted">{t("map.keys")}</small>
    </div>
    <div ref={canvas} className="map-canvas" data-testid="work-map-canvas" data-bounded={shown.bounded} onScroll={measure} onKeyDown={press} {...drag}>
      <div style={{ width: layout.width * zoom, height: layout.height * zoom }}><div className="map-stage" style={{ width: layout.width, height: layout.height, transform: `scale(${zoom})` }}>
        <svg className="map-edges" width={layout.width + 40} height={layout.height} aria-hidden="true">
          {shown.edges.map((edge) => <path key={`${edge.from.node.id}>${edge.to.node.id}`} d={edgePath(edge.from, edge.to)} />)}
          {shown.links.map((link) => <path key={`${link.from.node.id}~${link.to.node.id}`} className="map-link" d={linkPath(link.from, link.to)} />)}
        </svg>
        {shown.placed.map(({ node, x, y, expanded: open }) => <div key={node.id} data-node-id={node.id} data-kind={node.kind} data-state={node.state}
          className={`map-node map-kind-${node.kind} map-state-${node.state}${node.id === selectedId ? " map-selected" : ""}${hits.has(node.id) ? " map-hit" : ""}`}
          style={{ left: x, top: y, width: LAYOUT.nodeWidth, height: LAYOUT.nodeHeight }}>
          <button type="button" className="map-node-main" aria-pressed={node.id === selectedId} title={textOf(t, node.title)} onClick={() => onSelect(node.id)} onDoubleClick={() => onOpen?.(node)}
            onKeyDown={(event) => { if (event.key === "Enter" && node.id === selectedId && onOpen) { event.preventDefault(); onOpen(node); } }}>
            <NodeLabel node={node} /><span className="map-node-status">{node.statusText ? textOf(t, node.statusText) : <Tagged value={node.status} />}{node.blocking ? " · !" : ""}</span>
          </button>
          {node.children.length > 0 && node !== root && <button type="button" className="map-toggle" aria-expanded={open}
            aria-label={t(open ? "map.collapse" : "map.expand", { name: textOf(t, node.title) })} onClick={() => onToggle(node.id)}>{open ? "−" : "+"}</button>}
        </div>)}
      </div></div>
    </div>
  </>;
}

type DragHandlers = { onPointerDown: (event: PointerEvent<HTMLDivElement>) => void; onPointerMove: (event: PointerEvent<HTMLDivElement>) => void; onPointerUp: () => void; onPointerCancel: () => void };

/** A mouse drag on the empty canvas moves it; touch already scrolls by itself. */
function useDrag(canvas: RefObject<HTMLDivElement | null>): DragHandlers {
  const start = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const end = (): void => { start.current = null; canvas.current?.classList.remove("map-dragging"); };
  return {
    onPointerDown: (event) => {
      const box = canvas.current;
      if (!box || event.pointerType !== "mouse" || event.button !== 0 || (event.target as Element).closest("button")) return;
      const edge = box.getBoundingClientRect();
      if (event.clientX > edge.left + box.clientWidth || event.clientY > edge.top + box.clientHeight) return; // a scroll bar
      start.current = { x: event.clientX, y: event.clientY, left: box.scrollLeft, top: box.scrollTop };
      box.setPointerCapture(event.pointerId);
      box.classList.add("map-dragging");
    },
    onPointerMove: (event) => { const from = start.current; if (from) canvas.current?.scrollTo(from.left - (event.clientX - from.x), from.top - (event.clientY - from.y)); },
    onPointerUp: end, onPointerCancel: end,
  };
}

/** Zoom around the middle of the visible part, or around the pointer with Ctrl + wheel. */
function useZoom(canvas: RefObject<HTMLDivElement | null>, zoom: number, setZoom: (zoom: number) => void): (next: number, at?: { x: number; y: number }) => void {
  const anchor = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const zoomTo = (wanted: number, at?: { x: number; y: number }): void => {
    const box = canvas.current;
    const next = clampZoom(wanted);
    if (!box || next === zoom) return;
    const point = at ?? { x: box.clientWidth / 2, y: box.clientHeight / 2 };
    anchor.current = { ...point, left: (box.scrollLeft + point.x) / zoom, top: (box.scrollTop + point.y) / zoom };
    setZoom(next);
  };
  useLayoutEffect(() => {
    const point = anchor.current;
    anchor.current = null;
    if (point) canvas.current?.scrollTo(point.left * zoom - point.x, point.top * zoom - point.y);
  }, [canvas, zoom]);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const latest = useRef(zoomTo);
  latest.current = zoomTo;
  useEffect(() => {
    const box = canvas.current;
    const wheel = (event: WheelEvent): void => {
      if (!event.ctrlKey || !box) return;
      event.preventDefault(); // else the browser zooms the whole page
      const edge = box.getBoundingClientRect();
      latest.current(zoomRef.current * (event.deltaY < 0 ? ZOOM.step : 1 / ZOOM.step), { x: event.clientX - edge.left, y: event.clientY - edge.top });
    };
    box?.addEventListener("wheel", wheel, { passive: false });
    return () => box?.removeEventListener("wheel", wheel);
  }, [canvas]);
  return zoomTo;
}

export function TreeList({ root, expanded, selectedId, hits, onSelect, onToggle }: TreeProps): ReactElement {
  const t = useT();
  const [limit, setLimit] = useState(LIST_PAGE);
  const rows = visibleRows(root, expanded);
  const shown = rows.slice(0, limit);
  const list = useRef<HTMLUListElement>(null);
  // One row is in the tab order: the one the keys were on, else the selected one, else the first.
  const [active, setActive] = useState<string | null>(null);
  const at = [active, selectedId, root.id].find((id) => shown.some((row) => row.node.id === id));
  const press = (event: KeyboardEvent<HTMLUListElement>): void => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const onToggleButton = event.target instanceof Element && event.target.closest(".map-toggle") !== null;
    if (onToggleButton && (event.key === "Enter" || event.key === " ")) return;
    const step = treeKey(shown, at ?? root.id, event.key);
    if (!step) return;
    event.preventDefault();
    if (step.toggle) onToggle(step.toggle);
    if (step.select) onSelect(step.select);
    if (!step.focus) return;
    setActive(step.focus);
    [...(list.current?.children ?? [])].find((item): item is HTMLElement => item instanceof HTMLElement && item.dataset.nodeId === step.focus)?.focus();
  };
  return <><p className="control-muted">{t("tree.keys")}</p><ul className="map-list" role="tree" aria-label={t("map.title")} data-testid="work-map-list" ref={list} onKeyDown={press}>
    {shown.map(({ node, depth, expanded: open }) => <li key={node.id} role="treeitem" aria-level={depth + 1} tabIndex={node.id === at ? 0 : -1}
      aria-expanded={node.children.length ? open : undefined} aria-selected={node.id === selectedId} data-node-id={node.id} data-state={node.state}
      className={`map-row map-state-${node.state}${node.id === selectedId ? " map-selected" : ""}${hits.has(node.id) ? " map-hit" : ""}`} style={{ paddingLeft: depth * 18 }}>
      {node.children.length > 0 && depth > 0
        ? <button type="button" className="map-toggle" tabIndex={-1} aria-label={t(open ? "map.collapse" : "map.expand", { name: textOf(t, node.title) })} onClick={() => { setActive(node.id); onToggle(node.id); }}>{open ? "−" : "+"}</button>
        : <span className="map-toggle-space" />}
      <button type="button" className="map-row-main" tabIndex={-1} onClick={() => { setActive(node.id); onSelect(node.id); }}><NodeLabel node={node} /></button>
      {node.statusText ? <span className="work-chip">{textOf(t, node.statusText)}</span> : <Chip value={node.status} />}
    </li>)}
  </ul>{rows.length > limit && <button type="button" className="control-button" onClick={() => setLimit(limit + LIST_PAGE)}>{t("map.showMore", { shown: limit, total: rows.length })}</button>}</>;
}
