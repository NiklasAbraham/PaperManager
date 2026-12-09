/** Pure parts of the explorer's overlay layers: marker colours, grouping, shapes, hit-testing and the
 * legend text. The canvas drawing that uses them is in TopicMap.tsx. */
import type { FeedPoint, QueryNeighbour, QueryPlacement } from "./explorerApi";
import type { MapPoint } from "./api";
import { NEUTRAL } from "./helpers";
import { MAP_NEUTRAL, type ColorMode } from "./mapSettings";

export const ACCENT = "#7c3aed";

/** A pasted idea on the map. Lives in component state only. */
export interface Idea {
  key: string;
  label: string;
  /** Not placed: no library paper was similar enough; the nearest are still listed. */
  placed: boolean;
  x: number; y: number;
  mode: "document" | "query";
  neighbours: QueryNeighbour[];
  /** First characters of the text, for the list only (the full text is never kept after the call). */
  preview: string;
}

export interface MapOverlay {
  feed: FeedPoint[];
  ideas: Idea[];
}

export const EMPTY_OVERLAY: MapOverlay = { feed: [], ideas: [] };

export function ideaFromPlacement(p: QueryPlacement, key: string, label: string, text: string): Idea {
  return {
    key, label, placed: !!p.placed && typeof p.x === "number" && typeof p.y === "number",
    x: p.x ?? 0, y: p.y ?? 0, mode: p.mode ?? "document", neighbours: p.neighbours,
    preview: text.trim().replace(/\s+/g, " ").slice(0, 80),
  };
}

/** Next free idea number, so a removed idea's label is reused and labels stay short. */
export function nextIdeaLabel(ideas: Pick<Idea, "label">[]): string {
  const used = new Set(ideas.map((i) => i.label));
  for (let n = 1; ; n++) if (!used.has(`Idea ${n}`)) return `Idea ${n}`;
}

/** Colour of every feed marker. Cluster and project colouring carry over through the nearest library paper's
 * dot; year and status describe library papers and mean nothing for a candidate, so those modes (and "none")
 * use one colour. */
export function feedColors(feed: FeedPoint[], pts: Pick<MapPoint, "id">[], colors: string[], mode: ColorMode): string[] {
  if (mode !== "cluster" && mode !== "project") return feed.map(() => ACCENT);
  const at = new Map<string, number>();
  pts.forEach((p, i) => at.set(p.id, i));
  return feed.map((f) => {
    const i = f.nn ? at.get(f.nn) : undefined;
    const c = i === undefined ? undefined : colors[i];
    return c && c !== MAP_NEUTRAL && c !== NEUTRAL ? c : ACCENT;
  });
}

/** Feed marker indices grouped by colour, so a canvas draws one path per colour. */
export function groupByColor(colors: string[]): { color: string; idx: number[] }[] {
  const m = new Map<string, number[]>();
  colors.forEach((c, i) => { const a = m.get(c); if (a) a.push(i); else m.set(c, [i]); });
  return [...m.entries()].map(([color, idx]) => ({ color, idx }));
}

/** Diamond outline centred on (x, y) with half-diagonal r, as a closed sub-path on `g`. */
export function diamondPath(g: Pick<CanvasRenderingContext2D, "moveTo" | "lineTo" | "closePath">, x: number, y: number, r: number): void {
  g.moveTo(x, y - r); g.lineTo(x + r, y); g.lineTo(x, y + r); g.lineTo(x - r, y); g.closePath();
}

/** Vertices of a five-point star (outer radius r, inner 0.45 r), point up. */
export function starVertices(x: number, y: number, r: number): [number, number][] {
  const out: [number, number][] = [];
  for (let i = 0; i < 10; i++) {
    const a = -Math.PI / 2 + (i * Math.PI) / 5, rad = i % 2 === 0 ? r : r * 0.45;
    out.push([x + Math.cos(a) * rad, y + Math.sin(a) * rad]);
  }
  return out;
}

/** Index of the marker nearest to (x, y) within `radius`, or -1. Markers are few (thousands at most): a linear scan. */
export function nearestMarker(xs: ArrayLike<number>, ys: ArrayLike<number>, x: number, y: number, radius = 8, visible?: (i: number) => boolean): number {
  let best = -1, bestD = Infinity;
  for (let i = 0; i < xs.length; i++) {
    if (visible && !visible(i)) continue;
    const d = Math.hypot(xs[i] - x, ys[i] - y);
    if (d <= radius && d < bestD) { bestD = d; best = i; }
  }
  return best;
}

/** "3 authors, 2026-11-19, arxiv" line of the hover card. */
export function feedMeta(f: Pick<FeedPoint, "a" | "d" | "s">): string {
  const who = f.a.length ? f.a.join(", ") : "";
  return [who, f.d, f.s].filter(Boolean).join(" · ");
}

export function feedCountText(o: { placed: number; not_placed: number; truncated: number }): string {
  const parts = [`${o.placed} placed`];
  if (o.not_placed) parts.push(`${o.not_placed} candidate${o.not_placed === 1 ? "" : "s"} not placed`);
  if (o.truncated) parts.push(`${o.truncated} older not shown`);
  return parts.join(" · ");
}
