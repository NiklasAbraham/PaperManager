/**
 * Typed API of the optional paper feed (.specs/018_paper_feed.md).
 * Every route except `getFeedStatus` answers 404 when the instance has the feed switched off.
 */
import { apiFetch } from "./client";

export type FeedSource = "arxiv" | "biorxiv" | "medrxiv";
export type FeedMode = "classifier" | "similarity" | "newest";
export type FeedLabel = 1 | -1 | 0 | null;

export interface FeedConfig {
  sources: FeedSource[];
  arxiv_categories: string[];
  digest_days: number;
  min_score: number;
}

export interface FeedQuality {
  auc: number;
  positives: number;
  held_out: number;
}

export interface FeedStatus {
  enabled: boolean;
  state?: "idle" | "refreshing";
  last_refresh?: string | null;
  next_refresh?: string | null;
  candidates?: number;
  embedded?: number;
  mode?: FeedMode | null;
  positives?: number | null;
  quality?: FeedQuality | null;
  error?: string | null;
}

export interface FeedNeighbour {
  paper_id: string;
  title: string;
  similarity: number;
}

/** How close a paper is to a group of library papers: the cosine mean of its three nearest ones, and its place (0 to 100) among the window's papers. */
export interface FeedCloseness {
  closeness: number;
  percentile: number;
}

export interface FeedProjectScore extends FeedCloseness {
  id: string;
  name: string;
  nearest: { paper_id: string; title: string };
}

export interface FeedProjectInfo {
  id: string;
  name: string;
  n_papers: number;
  embedded: number;
}

/** One private collection's reading of a paper: how many of its snippets the paper hits, and whether that is a majority. */
export interface FeedCollectionScore {
  slug: string;
  name: string;
  hits: number;
  of: number;
  member: boolean;
  margin: number;
  /** Title of the snippet the paper is nearest to. */
  nearest: string;
}

export interface FeedCollectionInfo {
  slug: string;
  name: string;
  snippets: number;
  /** Hits needed to be a member. */
  needed?: number;
  /** Share of the stored feed that qualifies. */
  reference_rate?: number;
}

export interface FeedItem {
  id: string;
  source: FeedSource;
  title: string;
  authors: string[];
  abstract: string;
  published: string;
  url: string;
  doi: string | null;
  categories: string[];
  score: number | null;
  neighbours: FeedNeighbour[];
  in_library: boolean;
  library_paper_id: string | null;
  my_label: FeedLabel;
  /** Closeness to the whole library; absent on an older server. */
  library_closeness?: FeedCloseness | null;
  /** The best-fitting projects (three), the one ranked by first. */
  projects?: FeedProjectScore[];
  /** Reading of each private collection on the server (absent on an older server). */
  collections?: FeedCollectionScore[];
}

export interface FeedDigest {
  mode: FeedMode;
  total: number;
  days: number;
  skip: number;
  limit: number;
  positives: number;
  quality: FeedQuality | null;
  configured: boolean;
  items: FeedItem[];
  /** Projects with enough papers to be scored; the choices of "Rank by". */
  projects?: FeedProjectInfo[];
  /** The project the list is ranked by, if any. */
  project?: string | null;
  /** Private collections on the server; the choices of "Rank by" next to the projects. */
  collections?: FeedCollectionInfo[];
  /** The collection the list is filtered and ranked by, if any. */
  collection?: string | null;
}

const JSON_HEADERS = { "Content-Type": "application/json" };
const enc = encodeURIComponent;

export function getFeedStatus(): Promise<FeedStatus> {
  return apiFetch("/feed/status");
}

export function getFeedConfig(): Promise<FeedConfig> {
  return apiFetch("/feed/config");
}

export function putFeedConfig(config: FeedConfig): Promise<FeedConfig> {
  return apiFetch("/feed/config", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(config) });
}

export type FeedSort = "score" | "library";

export function listFeed(params: { days?: number; skip?: number; limit?: number; include_rated?: boolean; source?: FeedSource; project?: string; sort?: FeedSort; collection?: string } = {}): Promise<FeedDigest> {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null) sp.set(k, String(v));
  }
  const q = sp.toString();
  return apiFetch(`/feed${q ? `?${q}` : ""}`);
}

export function rateFeedItem(id: string, value: 1 | -1): Promise<{ id: string; my_label: 1 | -1 }> {
  return apiFetch(`/feed/${enc(id)}/rate`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ value }) });
}

export function dismissFeedItem(id: string): Promise<{ id: string; my_label: 0 }> {
  return apiFetch(`/feed/${enc(id)}/dismiss`, { method: "POST" });
}

export function clearFeedLabel(id: string): Promise<{ id: string; my_label: null }> {
  return apiFetch(`/feed/${enc(id)}/label`, { method: "DELETE" });
}

export function addFeedItem(id: string, projectId?: string): Promise<{ id: string; my_label: 1; paper_id: string | null }> {
  return apiFetch(`/feed/${enc(id)}/add`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(projectId ? { project_id: projectId } : {}),
  });
}

export function refreshFeed(): Promise<{ started: boolean }> {
  return apiFetch("/feed/refresh", { method: "POST" });
}

export type TrendingInterval = "3 Days" | "7 Days" | "30 Days" | "90 Days" | "All time";

export interface TrendingItem extends FeedItem {
  rank: number | null;
  votes: number | null;
  visits: number | null;
}

export interface TrendingList {
  interval: TrendingInterval;
  pulled_at: string | null;
  total: number;
  mode: FeedMode;
  items: TrendingItem[];
  pull?: { fetched: number; new: number; embedded: number; error: string | null };
}

/** The last pulled alphaXiv trending list, in its own rank order, with scores and nearest library papers. */
export function getTrending(interval: TrendingInterval = "7 Days"): Promise<TrendingList> {
  return apiFetch(`/feed/trending?interval=${enc(interval)}`);
}

/** Pull alphaXiv's trending list now and return it. */
export function pullTrending(interval: TrendingInterval = "7 Days", limit = 50): Promise<TrendingList> {
  return apiFetch("/feed/trending/pull", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ interval, limit }) });
}
