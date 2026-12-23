// SPDX-License-Identifier: AGPL-3.0-only
// 工作心智圖: pure view logic of the canvas. Which part of a layout is drawn, the zoom steps, and where a key moves to.
import { LAYOUT, type Layout, type Placed } from "./work-map";

/** A tree with more visible nodes than this draws only what is near the visible part; a smaller one is drawn whole. */
export const CULL_ABOVE = 300;
/** Drawn beyond each side of the visible part, so a short scroll shows no gap. */
export const OVERSCAN = 400;
/** Rows of the list view drawn at first, and added by "show more". */
export const LIST_PAGE = 300;
export const ZOOM = { min: 0.3, max: 2, step: 1.25 } as const;

export type Viewport = { left: number; top: number; width: number; height: number };
export type Link = { from: string; to: string };
export type Drawn = { placed: Placed[]; edges: Layout["edges"]; links: Array<{ from: Placed; to: Placed }>; bounded: boolean };

export function clampZoom(zoom: number): number {
  return Math.min(ZOOM.max, Math.max(ZOOM.min, Math.round(zoom * 100) / 100));
}

/** The zoom that shows the whole width, never larger than 100%. */
export function fitZoom(layout: Pick<Layout, "width" | "height">, width: number, height: number): number {
  if (!width || !height) return 1;
  return clampZoom(Math.min(1, width / layout.width, height / layout.height));
}

type Box = { left: number; top: number; right: number; bottom: number };
const boxOf = (a: Placed, b: Placed = a): Box => ({
  left: Math.min(a.x, b.x), top: Math.min(a.y, b.y), right: Math.max(a.x, b.x) + LAYOUT.nodeWidth, bottom: Math.max(a.y, b.y) + LAYOUT.nodeHeight,
});

/** The nodes, tree edges and dependency links to draw. ``viewport`` is in screen pixels, the layout in its own units. */
export function drawn(layout: Layout, links: readonly Link[], viewport: Viewport, zoom: number, selectedId: string | null): Drawn {
  const byId = new Map(layout.placed.map((item) => [item.node.id, item]));
  const pairs = links.flatMap((link) => {
    const from = byId.get(link.from);
    const to = byId.get(link.to);
    return from && to ? [{ from, to }] : [];
  });
  if (layout.placed.length <= CULL_ABOVE) return { placed: layout.placed, edges: layout.edges, links: pairs, bounded: false };
  const area: Box = { left: viewport.left / zoom - OVERSCAN, top: viewport.top / zoom - OVERSCAN,
    right: (viewport.left + viewport.width) / zoom + OVERSCAN, bottom: (viewport.top + viewport.height) / zoom + OVERSCAN };
  const inside = (box: Box): boolean => box.right >= area.left && box.left <= area.right && box.bottom >= area.top && box.top <= area.bottom;
  const near = (pair: { from: Placed; to: Placed }): boolean => inside(boxOf(pair.from)) || inside(boxOf(pair.to));
  return { placed: layout.placed.filter((item) => item.node.id === selectedId || inside(boxOf(item))),
    edges: layout.edges.filter(near), links: pairs.filter(near), bounded: true };
}

export type KeyMove = { select: string } | { toggle: string } | null;

/** Arrow keys: left to the parent, right into (or open) the children, up and down along the same level. */
export function keyMove(layout: Layout, selectedId: string | null, key: string): KeyMove {
  const here = layout.placed.find((item) => item.node.id === selectedId);
  if (!here) return key.startsWith("Arrow") && layout.placed.length ? { select: layout.placed[0].node.id } : null;
  if (key === "ArrowLeft") {
    const parent = layout.edges.find((edge) => edge.to.node.id === selectedId)?.from;
    return parent ? { select: parent.node.id } : null;
  }
  if (key === "ArrowRight") {
    if (!here.node.children.length) return null;
    return here.expanded ? { select: here.node.children[0].id } : { toggle: here.node.id };
  }
  if (key !== "ArrowUp" && key !== "ArrowDown") return null;
  const level = layout.placed.filter((item) => item.depth === here.depth);
  const next = level[level.findIndex((item) => item.node.id === selectedId) + (key === "ArrowDown" ? 1 : -1)];
  return next ? { select: next.node.id } : null;
}

/** A dependency: from the right side of the needed task around to the task that waits for it. */
export function linkPath(from: Placed, to: Placed): string {
  const x1 = from.x + LAYOUT.nodeWidth;
  const y1 = from.y + LAYOUT.nodeHeight * 0.75;
  const x2 = to.x + LAYOUT.nodeWidth;
  const y2 = to.y + LAYOUT.nodeHeight * 0.25;
  const bend = Math.max(x1, x2) + 28;
  return `M${x1},${y1} C${bend},${y1} ${bend},${y2} ${x2},${y2}`;
}
