/** Pure geometry of the topic map's select tool: point-in-polygon, rectangles, simplifying a free-hand path and
 * picking the dots inside. Screen coordinates (logical px); no canvas, no React. */

export type Pt = [number, number];

/** Even-odd ray casting. Points on an edge may fall either way; a polygon with fewer than 3 vertices contains nothing. */
export function pointInPolygon(x: number, y: number, poly: readonly Pt[]): boolean {
  const n = poly.length;
  if (n < 3) return false;
  let inside = false;
  for (let i = 0, j = n - 1; i < n; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** The four corners of the rectangle spanned by two opposite corners (any order). */
export function rectPolygon(a: Pt, b: Pt): Pt[] {
  const x0 = Math.min(a[0], b[0]), x1 = Math.max(a[0], b[0]), y0 = Math.min(a[1], b[1]), y1 = Math.max(a[1], b[1]);
  return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
}

export interface Bounds { x0: number; y0: number; x1: number; y1: number }

export function polygonBounds(poly: readonly Pt[]): Bounds | null {
  if (!poly.length) return null;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of poly) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
  return { x0, y0, x1, y1 };
}

/** Appends `p` to a free-hand path unless it is closer than `minDist` to the last point (keeps the polygon small). */
export function extendPath(path: Pt[], p: Pt, minDist = 3): Pt[] {
  const last = path[path.length - 1];
  if (last && Math.hypot(p[0] - last[0], p[1] - last[1]) < minDist) return path;
  return [...path, p];
}

/** A gesture shorter than this (in px, bounding-box diagonal) is a click, not a selection. */
export const CLICK_EXTENT = 5;

export function isClickGesture(poly: readonly Pt[], threshold = CLICK_EXTENT): boolean {
  const b = polygonBounds(poly);
  return !b || Math.hypot(b.x1 - b.x0, b.y1 - b.y0) < threshold;
}

/** Indices (into `xs` / `ys`, or into `only` when given) of the points inside the polygon; a bounding-box test
 * first so a large map costs one comparison per point outside it. */
export function selectInPolygon(xs: ArrayLike<number>, ys: ArrayLike<number>, poly: readonly Pt[], only?: readonly number[]): number[] {
  const b = polygonBounds(poly);
  if (!b || poly.length < 3) return [];
  const out: number[] = [];
  const test = (i: number) => {
    const x = xs[i], y = ys[i];
    if (x < b.x0 || x > b.x1 || y < b.y0 || y > b.y1) return;
    if (pointInPolygon(x, y, poly)) out.push(i);
  };
  if (only) for (const i of only) test(i);
  else for (let i = 0; i < xs.length; i++) test(i);
  return out;
}

/** The selection after a gesture: `additive` (shift) unions the hits with the current ids, otherwise they replace it. */
export function mergeSelection(current: ReadonlySet<string>, hits: Iterable<string>, additive: boolean): Set<string> {
  const next = additive ? new Set(current) : new Set<string>();
  for (const id of hits) next.add(id);
  return next;
}

/** A click on one dot: with shift it toggles, without it replaces the selection by that dot. */
export function clickSelection(current: ReadonlySet<string>, id: string, additive: boolean): Set<string> {
  if (!additive) return new Set([id]);
  const next = new Set(current);
  if (next.has(id)) next.delete(id); else next.add(id);
  return next;
}
