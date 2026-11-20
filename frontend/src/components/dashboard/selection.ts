/** Pure helpers of the selection panel: what a selection contains, how it splits into clusters, and what the
 * actions send (titles, chat attachments, a file name). */
import type { MapCluster, MapPoint } from "./api";

export interface SelPaper {
  id: string; title: string; year: number | null; status: "unread" | "reading" | "read"; cluster: number; x: number; y: number;
}

export const CHAT_MAX_PAPERS = 20;
export const LIST_PAGE = 200;

export const toSelPaper = (p: MapPoint): SelPaper => ({
  id: p.id, title: p.t, year: typeof p.yr === "number" ? p.yr : null, status: p.s ?? "unread", cluster: p.c, x: p.x, y: p.y,
});

/** Library papers of the map that are in the selection, in map order (references never count). */
export function selectedPapers(points: MapPoint[], selected: ReadonlySet<string>): SelPaper[] {
  return points.filter((p) => !p.r && selected.has(p.id)).map(toSelPaper);
}

export interface Share { id: number; label: string; color: string; muted: boolean; count: number; share: number }

/** Papers per cluster, biggest first; a cluster the map no longer lists is grouped as "Other". */
export function composition(papers: SelPaper[], clusters: Pick<MapCluster, "id" | "label" | "color" | "muted">[]): Share[] {
  const by = new Map<number, number>();
  for (const p of papers) by.set(p.cluster, (by.get(p.cluster) ?? 0) + 1);
  const out: Share[] = [];
  for (const [id, count] of by) {
    const c = clusters.find((k) => k.id === id);
    out.push({ id, label: c?.label ?? "Other", color: c?.color ?? "#9ca3af", muted: !!c?.muted, count, share: papers.length ? count / papers.length : 0 });
  }
  return out.sort((a, b) => b.count - a.count || a.id - b.id);
}

/** The `n` papers closest to the group's centre on the map: what "Ask the chat" attaches (the chat takes at most 20). */
export function nearestToCentre(papers: SelPaper[], n = CHAT_MAX_PAPERS): SelPaper[] {
  if (papers.length <= n) return papers;
  const cx = papers.reduce((s, p) => s + p.x, 0) / papers.length, cy = papers.reduce((s, p) => s + p.y, 0) / papers.length;
  return [...papers].sort((a, b) => Math.hypot(a.x - cx, a.y - cy) - Math.hypot(b.x - cx, b.y - cy)).slice(0, n);
}

/** The papers as the knowledge chat's attachment list (`{id, title, year}`). */
export const chatAttachments = (papers: SelPaper[]) => nearestToCentre(papers).map((p) => ({ id: p.id, title: p.title, year: p.year }));

export const titlesText = (papers: SelPaper[]) => papers.map((p) => p.title).join("\n");

export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
