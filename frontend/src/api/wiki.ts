/**
 * Typed API for project wikis (.specs/024_project_wiki.md): an LLM-written, multi-page markdown wiki
 * per project, built and kept up to date in the background.
 */
import { apiFetch } from "./client";

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const JSON_HEADERS = { "Content-Type": "application/json" };

export type WikiStatus = "idle" | "queued" | "running" | "done" | "failed" | "cancelled" | "interrupted";
export type WikiPageKind = "index" | "overview" | "concept" | "log";
export type WikiModel = "fast" | "inkling" | "claude" | "claude-work";

export interface WikiState {
  status: WikiStatus;
  stage: string;
  progress: number;
  message: string;
  error: string;
  model: WikiModel;
  owner: string;
  created_at: string;
  updated_at: string;
  started_at: string;
  finished_at: string;
  ingested: number;
  inbox: number;
}

export interface WikiPageSummary {
  slug: string;
  kind: WikiPageKind;
  title: string;
  summary: string;
  updated_at: string;
  created_at: string;
  human_edited_at: string | null;
  edited_by: string | null;
  has_previous: boolean;
  source_count: number;
}

export interface WikiPage extends WikiPageSummary {
  markdown: string;
  papers: { id: string; title: string; year: number | null }[];
  backlinks: { slug: string; title: string }[];
}

export interface WikiOverview {
  wiki: WikiState | null;
  pages: WikiPageSummary[];
  pending: number;
  running: boolean;
  can_edit: boolean;
  auto: boolean;
  models: { id: WikiModel; label: string; available: boolean; enabled?: boolean; note?: string }[];
  default_model: WikiModel;
}

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/wiki`;

export function getWiki(projectId: string): Promise<WikiOverview> {
  return apiFetch<WikiOverview>(base(projectId));
}

export function getWikiPage(projectId: string, slug: string): Promise<WikiPage> {
  return apiFetch<WikiPage>(`${base(projectId)}/pages/${encodeURIComponent(slug)}`);
}

export function saveWikiPage(projectId: string, slug: string, markdown: string): Promise<WikiPage> {
  return apiFetch<WikiPage>(`${base(projectId)}/pages/${encodeURIComponent(slug)}`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ markdown }),
  });
}

export function restoreWikiPage(projectId: string, slug: string): Promise<WikiPage> {
  return apiFetch<WikiPage>(`${base(projectId)}/pages/${encodeURIComponent(slug)}/restore`, { method: "POST" });
}

export function buildWiki(projectId: string, model: WikiModel, rebuild = false): Promise<WikiOverview> {
  return apiFetch<WikiOverview>(`${base(projectId)}/build`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ model, rebuild }),
  });
}

export function cancelWiki(projectId: string): Promise<WikiOverview> {
  return apiFetch<WikiOverview>(`${base(projectId)}/cancel`, { method: "POST" });
}

export interface InboxResult {
  id: string;
  project_id: string;
  project_name: string;
  started: boolean;
}

/** "Save to wiki": queue a chat answer or report to be worked into the project's wiki. */
export function fileIntoWiki(
  projectId: string,
  item: { title: string; markdown: string; origin: "chat" | "report"; origin_id?: string },
): Promise<InboxResult> {
  return apiFetch<InboxResult>(`${base(projectId)}/inbox`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(item),
  });
}

/** Downloads the wiki as an Obsidian vault (.zip). */
export async function downloadWikiVault(projectId: string): Promise<void> {
  const res = await fetch(`${BASE}${base(projectId)}/export`, { credentials: "include" });
  if (!res.ok) throw new Error(`API ${res.status}: ${await res.text()}`);
  const m = /filename="?([^";]+)"?/i.exec(res.headers.get("Content-Disposition") ?? "");
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = m ? m[1] : "wiki.zip";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const isWikiActive = (s?: WikiStatus | null) => s === "queued" || s === "running";
