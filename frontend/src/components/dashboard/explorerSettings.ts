/** URL settings of the explorer's feed layer, next to (and independent of) the map settings in mapSettings.ts.
 * Only non-default values are written, so an old link without these keys parses to the defaults and a default
 * view keeps a clean URL. Ideas and the selection are never in the URL. */

export interface ExplorerSettings {
  /** Show the feed layer (only when the instance has the feed on). */
  feed: boolean;
  /** Candidates published in the last N days. */
  feedDays: number;
  /** Minimum digest score, 0 = no floor. */
  feedMin: number;
}

export const EXPLORER_LIMITS = { feedDays: [1, 30], feedMin: [0, 1] } as const;
export const EXPLORER_DEFAULTS: ExplorerSettings = { feed: false, feedDays: 7, feedMin: 0 };
export const EXPLORER_KEYS = ["feed", "fd", "fs"] as const;

const num = (s: string | null): number | null => {
  if (s === null || s.trim() === "") return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
};

export function parseExplorer(params: URLSearchParams): ExplorerSettings {
  const d = num(params.get("fd")), s = num(params.get("fs"));
  return {
    feed: params.get("feed") === "1",
    feedDays: d === null ? EXPLORER_DEFAULTS.feedDays : Math.round(Math.min(30, Math.max(1, d))),
    feedMin: s === null ? EXPLORER_DEFAULTS.feedMin : Math.round(Math.min(1, Math.max(0, s)) * 100) / 100,
  };
}

/** Non-default explorer settings as query parameters. */
export function explorerToParams(e: ExplorerSettings): URLSearchParams {
  const p = new URLSearchParams();
  if (e.feed) p.set("feed", "1");
  if (e.feedDays !== EXPLORER_DEFAULTS.feedDays) p.set("fd", String(e.feedDays));
  if (e.feedMin !== EXPLORER_DEFAULTS.feedMin) p.set("fs", String(e.feedMin));
  return p;
}

/** Map settings and explorer settings as one query string (the map's keys first, as before). */
export function mergeParams(...parts: URLSearchParams[]): URLSearchParams {
  const out = new URLSearchParams();
  for (const part of parts) part.forEach((v, k) => out.set(k, v));
  return out;
}

export const isDefaultExplorer = (e: ExplorerSettings) => explorerToParams(e).toString() === "";
