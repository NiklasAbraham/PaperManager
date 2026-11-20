/** Typed calls of the topic map explorer: the overlay endpoints and the actions on a selection.
 * Everything uses the app's existing endpoints, except the two overlays (`/stats/topic-map/overlay/*`) and
 * `POST /export/bibtex` (BibTeX of a list of ids). */
import { apiFetch } from "../../api/client";
import { addFeedItem, getFeedStatus } from "../../api/feed";

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const JSON_HEADERS = { "Content-Type": "application/json" };

export type OverlayState = "ready" | "building" | "unavailable";

/** One feed candidate on the map. x, y are projected positions (approximate, see the help text). */
export interface FeedPoint {
  id: string; x: number; y: number;
  /** title, up to three authors, publication date, source, external url */
  t: string; a: string[]; d: string; s: string; u: string;
  /** library paper id when the user already owns it */
  lib: string | null;
  /** digest score when asked for, else null */
  sc: number | null;
  /** nearest library paper (its colour tints the marker) */
  nn: string | null;
}

export interface FeedOverlay {
  state: OverlayState;
  reason?: string;
  stale?: boolean;
  days: number;
  candidates: number; placed: number; not_placed: number; truncated: number;
  scoring: { mode: string | null; applied: boolean; note: string | null };
  points: FeedPoint[];
}

export interface QueryNeighbour { id: string; score: number; x: number; y: number; title: string; year: number | null; status: "unread" | "reading" | "read" }

export interface QueryPlacement {
  state: OverlayState;
  reason?: string;
  stale?: boolean;
  placed?: boolean;
  x?: number; y?: number;
  mode?: "document" | "query";
  neighbours: QueryNeighbour[];
}

/** Whether the optional feed is on. Anything but a clear yes is a no, so the layer stays hidden. */
export async function fetchFeedEnabled(): Promise<boolean> {
  try { return (await getFeedStatus()).enabled === true; } catch { return false; }
}

export async function fetchFeedOverlay(days: number, minScore: number): Promise<FeedOverlay | null> {
  try {
    const q = new URLSearchParams({ days: String(days) });
    if (minScore > 0) q.set("min_score", String(minScore));
    const d = await apiFetch<Partial<FeedOverlay>>(`/stats/topic-map/overlay/feed?${q}`);
    if (!d || (d.state !== "ready" && d.state !== "building" && d.state !== "unavailable")) return null;
    return {
      state: d.state, reason: d.reason, stale: d.stale, days: d.days ?? days,
      candidates: d.candidates ?? 0, placed: d.placed ?? 0, not_placed: d.not_placed ?? 0, truncated: d.truncated ?? 0,
      scoring: d.scoring ?? { mode: null, applied: false, note: null }, points: d.points ?? [],
    };
  } catch {
    return null;
  }
}

/** The pasted text goes to the server only for this call; nothing is stored there. */
export async function placeIdea(text: string): Promise<QueryPlacement> {
  const d = await apiFetch<Partial<QueryPlacement>>("/stats/topic-map/overlay/query", {
    method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ text }),
  });
  if (d.state !== "ready" && d.state !== "building" && d.state !== "unavailable") throw new Error("Unexpected answer");
  return { ...d, state: d.state, neighbours: d.neighbours ?? [] };
}

export const IDEA_MIN = 20, IDEA_MAX = 20000, MAX_IDEAS = 5;

export const addFeedCandidate = addFeedItem;

// ---------------------------------------------------------------------------- actions on a selection

/** Runs `fn` over `items` with at most `limit` calls in flight; reports progress; returns how many failed. */
export async function inBatches<T>(items: T[], fn: (item: T) => Promise<unknown>, onProgress?: (done: number) => void, limit = 6): Promise<number> {
  let next = 0, done = 0, failed = 0;
  async function worker() {
    while (next < items.length) {
      const item = items[next++];
      try { await fn(item); } catch { failed++; }
      onProgress?.(++done);
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return failed;
}

export async function addPapersToProject(projectId: string, ids: string[], onProgress?: (done: number) => void): Promise<number> {
  return inBatches(ids, (id) => apiFetch(`/projects/${encodeURIComponent(projectId)}/papers`, {
    method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ paper_id: id }),
  }), onProgress);
}

export async function tagPapers(name: string, ids: string[], onProgress?: (done: number) => void): Promise<number> {
  return inBatches(ids, (id) => apiFetch(`/papers/${encodeURIComponent(id)}/tags`, {
    method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name }),
  }), onProgress);
}

export async function createProjectNamed(name: string): Promise<{ id: string; name: string }> {
  return apiFetch("/projects", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name }) });
}

export async function listProjectsLite(): Promise<{ id: string; name: string }[]> {
  return apiFetch("/projects");
}

/** BibTeX of the listed papers the user may see (the server skips the others). */
export async function fetchBibtex(ids: string[]): Promise<string> {
  const res = await fetch(`${BASE}/export/bibtex`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ ids }), credentials: "include" });
  if (!res.ok) throw new Error(`Export failed (${res.status})`);
  return res.text();
}

/** Confirmation is asked for above this many papers. */
export const CONFIRM_ABOVE = 50;
export const needsConfirm = (n: number) => n > CONFIRM_ABOVE;
