import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { getProject } from "../api/client";
import {
  buildWiki, cancelWiki, downloadWikiVault, getWiki, getWikiPage, isWikiActive, restoreWikiPage, saveWikiPage,
} from "../api/wiki";
import type { WikiModel, WikiOverview, WikiPage, WikiPageSummary } from "../api/wiki";
import InklingSwitch from "../components/wiki/InklingSwitch";
import WikiMarkdown from "../components/wiki/WikiMarkdown";
import { Badge, ErrorNote, ProgressBar, Spinner, btnPrimary, btnSecondary, errorMessage } from "../components/insights/ui";
import { formatDate, formatDateTime } from "../components/insights/format";

const POLL_MS = 3000;
const GROUPS: { kind: WikiPageSummary["kind"]; label: string }[] = [
  { kind: "index", label: "" },
  { kind: "overview", label: "" },
  { kind: "concept", label: "Concepts" },
  { kind: "log", label: "" },
];
const STATUS_TONE: Record<string, "neutral" | "accent" | "ok" | "warn" | "error"> = {
  queued: "accent", running: "accent", done: "ok", failed: "error", cancelled: "warn", interrupted: "warn", idle: "neutral",
};

function ModelSelect({ data, value, onChange }: { data: WikiOverview; value: WikiModel; onChange: (m: WikiModel) => void }) {
  return (
    <select aria-label="Model" className="rounded-lg border border-line bg-raised px-2 py-1.5 text-sm text-ink-2"
      value={value} onChange={(e) => onChange(e.target.value as WikiModel)}>
      {data.models.map((m) => (
        <option key={m.id} value={m.id} disabled={!m.available}>
          {m.label}{m.available ? "" : m.id === "inkling" ? (m.enabled === false ? " (switched off)" : " (not configured)") : " (no key)"}
        </option>
      ))}
    </select>
  );
}

/** /projects/:id/wiki/:slug: the project's LLM-written wiki (.specs/024_project_wiki.md). */
export default function ProjectWiki() {
  const { id = "", slug = "index" } = useParams();
  const navigate = useNavigate();
  const [projectName, setProjectName] = useState("");
  const [data, setData] = useState<WikiOverview | null>(null);
  const [page, setPage] = useState<WikiPage | null>(null);
  const [pageMissing, setPageMissing] = useState(false);
  const [model, setModel] = useState<WikiModel>("fast");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<{ slug: string; text: string } | null>(null);
  const editing = draft && draft.slug === slug ? draft.text : null;
  const setEditing = (text: string | null) => setDraft(text === null ? null : { slug, text });

  const active = isWikiActive(data?.wiki?.status) || !!data?.running;
  const known = useMemo(() => new Set((data?.pages ?? []).map((p) => p.slug)), [data?.pages]);

  const applyOverview = useCallback((d: WikiOverview) => {
    setData(d);
    setModel((m) => (d.wiki?.model ?? (d.models.find((x) => x.id === m)?.available ? m : d.default_model)));
    return d;
  }, []);
  const overviewFailed = useCallback((e: unknown) => {
    setError(errorMessage(e, "Could not load the wiki"));
    return null;
  }, []);
  const loadOverview = useCallback(() => getWiki(id).then(applyOverview, overviewFailed), [id, applyOverview, overviewFailed]);

  const applyPage = useCallback((p: WikiPage) => {
    setPage(p);
    setPageMissing(false);
  }, []);
  const pageFailed = useCallback((e: unknown) => {
    setPage(null);
    if (e instanceof Error && e.message.startsWith("API 404")) setPageMissing(true);
    else setError(errorMessage(e, "Could not load the page"));
  }, []);
  const loadPage = useCallback(() => getWikiPage(id, slug).then(applyPage, pageFailed), [id, slug, applyPage, pageFailed]);

  useEffect(() => {
    getProject(id).then((p) => setProjectName(p.name), () => undefined);
    getWiki(id).then(applyOverview, overviewFailed);
  }, [id, applyOverview, overviewFailed]);

  useEffect(() => {
    if (data?.wiki) getWikiPage(id, slug).then(applyPage, pageFailed);
  }, [id, slug, data?.wiki, applyPage, pageFailed]);

  // While a job runs: poll the state, and reload the open page when it finishes.
  useEffect(() => {
    if (!active) return;
    const t = setInterval(async () => {
      const d = await loadOverview();
      if (d && !isWikiActive(d.wiki?.status) && !d.running) loadPage();
    }, POLL_MS);
    return () => clearInterval(t);
  }, [active, loadOverview, loadPage]);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorMessage(e, `Could not ${label}`));
    } finally {
      setBusy(false);
    }
  };

  const build = (rebuild: boolean) => {
    if (rebuild && !window.confirm(
      "Rebuild the wiki from scratch? Every page not edited by hand is written again from all papers, " +
      "which costs tokens for every paper. Pages you edited and the log are kept.",
    )) return;
    act("start the build", async () => setData(await buildWiki(id, model, rebuild)));
  };

  const save = () =>
    act("save the page", async () => {
      setPage(await saveWikiPage(id, slug, editing ?? ""));
      setEditing(null);
      await loadOverview();
    });

  const restore = () => {
    if (!window.confirm("Swap this page with its previous version? You can swap back the same way.")) return;
    act("restore the page", async () => {
      setPage(await restoreWikiPage(id, slug));
      await loadOverview();
    });
  };

  const back = <Link to="/projects" className="text-sm text-ink-3 hover:text-accent">← Projects</Link>;

  if (!data) {
    return (
      <div className="mx-auto max-w-6xl px-6 py-8">
        {back}
        {error ? <div className="mt-4"><ErrorNote message={error} onRetry={loadOverview} /></div> : <Spinner label="Loading wiki" />}
      </div>
    );
  }

  const wiki = data.wiki;
  const editable = data.can_edit && page && (page.kind === "overview" || page.kind === "concept");

  return (
    <div className="mx-auto max-w-6xl px-6 py-8">
      <div className="mb-4">{back}</div>
      <header className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold text-ink">{projectName || "Project"} · Wiki</h1>
          <p className="mt-1 max-w-[70ch] text-sm text-ink-2">
            Pages the LLM writes from the project's papers and keeps up to date, so questions start from
            compiled knowledge. Mention <code>@project:</code> in the chat to use it there.
          </p>
          <div className="mt-2"><InklingSwitch onChange={() => void loadOverview()} /></div>
        </div>
        {wiki ? (
          <div className="flex flex-wrap items-center gap-2">
            {data.can_edit ? <ModelSelect data={data} value={model} onChange={setModel} /> : null}
            {!data.can_edit ? null : active ? (
              <button type="button" className={btnSecondary} disabled={busy} onClick={() => act("stop", async () => setData(await cancelWiki(id)))}>Stop</button>
            ) : (
              <>
                <button type="button" className={btnPrimary} disabled={busy} onClick={() => build(false)}>
                  Update{data.pending ? ` (${data.pending} new)` : ""}
                </button>
                <button type="button" className={btnSecondary} disabled={busy} onClick={() => build(true)}>Rebuild</button>
              </>
            )}
            <button type="button" className={btnSecondary} disabled={busy || !data.pages.length}
              onClick={() => act("export the wiki", () => downloadWikiVault(id))}
              title="Download every page as markdown files with front matter; open the folder as an Obsidian vault">
              ↓ Obsidian vault
            </button>
          </div>
        ) : null}
      </header>

      {error ? <div className="mb-4"><ErrorNote message={error} /></div> : null}

      {!wiki ? (
        <div className="rounded-xl border border-line bg-raised p-6">
          <h2 className="text-base font-semibold text-ink">No wiki yet</h2>
          <p className="mt-2 max-w-[70ch] text-sm text-ink-2">
            Building the wiki reads every paper of the project in batches and writes an overview, one page per
            key concept, an index and a log. That takes one model call per page touched, so a large project uses
            a fair number of tokens. {data.auto ? "Afterwards, new papers are worked in automatically within about ten minutes." : "Afterwards, press Update to work in new papers."}
          </p>
          {data.can_edit ? (
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <ModelSelect data={data} value={model} onChange={setModel} />
              <button type="button" className={btnPrimary} disabled={busy} onClick={() => build(false)}>Build wiki</button>
            </div>
          ) : <p className="mt-3 text-sm text-ink-3">You have read access to this project only.</p>}
        </div>
      ) : (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-ink-3">
            <Badge tone={STATUS_TONE[wiki.status] ?? "neutral"}>{wiki.status}</Badge>
            <span>{wiki.ingested} papers compiled</span>
            {data.pending ? <span>{data.pending} waiting</span> : null}
            {wiki.inbox ? <span>{wiki.inbox} saved answer{wiki.inbox > 1 ? "s" : ""} waiting</span> : null}
            {wiki.finished_at ? <span>updated {formatDateTime(wiki.finished_at)}</span> : null}
            <span>{data.auto ? "auto-update on" : "auto-update off"}</span>
            <span title="The model the last update was started with">
              model: {data.models.find((m) => m.id === wiki.model)?.label ?? wiki.model}
            </span>
          </div>
          {active ? (
            <div className="mb-5 max-w-xl">
              <ProgressBar value={wiki.progress} label="Wiki update progress" />
              <p className="mt-1 text-xs text-ink-3">{wiki.message || wiki.stage}</p>
            </div>
          ) : null}
          {wiki.status === "failed" && wiki.error ? <div className="mb-5"><ErrorNote message={`The last update failed: ${wiki.error}`} /></div> : null}

          <div className="grid gap-8 md:grid-cols-[14rem_minmax(0,1fr)]">
            <nav aria-label="Wiki pages" className="text-sm">
              {GROUPS.map(({ kind, label }) => {
                const items = data.pages.filter((p) => p.kind === kind);
                if (!items.length) return null;
                return (
                  <div key={kind} className="mb-3">
                    {label ? <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-ink-3">{label} ({items.length})</div> : null}
                    <ul className="space-y-0.5">
                      {items.map((p) => (
                        <li key={p.slug}>
                          <Link to={`/projects/${id}/wiki/${p.slug}`} title={p.summary}
                            className={`block truncate rounded px-2 py-1 ${p.slug === slug ? "bg-accent-lo text-accent" : "text-ink-2 hover:text-accent"}`}>
                            {p.title}{p.human_edited_at ? " ✎" : ""}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
              {!data.pages.length ? <p className="text-ink-3">No pages yet{active ? ": the first batch is being written." : "."}</p> : null}
            </nav>

            <article className="min-w-0">
              {pageMissing ? (
                <div className="text-sm text-ink-2">
                  <h2 className="text-xl font-semibold text-ink">{slug}</h2>
                  <p className="mt-2">This page has not been written yet. Pages appear as the LLM works through the papers.</p>
                  <button type="button" className="mt-3 text-accent hover:underline" onClick={() => navigate(`/projects/${id}/wiki`)}>Go to the index</button>
                </div>
              ) : !page ? (
                <Spinner label="Loading page" />
              ) : (
                <>
                  <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h2 className="text-2xl font-semibold text-ink">{page.title}</h2>
                      {page.summary && page.kind !== "index" ? <p className="mt-1 text-sm text-ink-2">{page.summary}</p> : null}
                      <p className="mt-1 text-xs text-ink-3">
                        Updated {formatDate(page.updated_at)}
                        {page.source_count ? ` · ${page.source_count} papers cited` : ""}
                        {page.human_edited_at ? ` · edited by hand${page.edited_by ? ` by ${page.edited_by}` : ""} on ${formatDate(page.human_edited_at)}; the LLM keeps these edits` : ""}
                      </p>
                    </div>
                    {editable && editing === null ? (
                      <div className="flex gap-2">
                        <button type="button" className={btnSecondary} disabled={busy || active} onClick={() => setEditing(page.markdown)}
                          title={active ? "The wiki is being updated" : "Edit this page by hand"}>Edit</button>
                        {page.has_previous ? (
                          <button type="button" className={btnSecondary} disabled={busy || active} onClick={restore}
                            title="Swap this page with its previous version">Undo last change</button>
                        ) : null}
                      </div>
                    ) : null}
                  </div>

                  {editing !== null ? (
                    <div>
                      <p className="mb-2 text-xs text-ink-3">
                        Markdown. Link pages with <code>[[slug]]</code>; keep the paper links as they are. When the LLM later
                        updates this page, it keeps what you wrote.
                      </p>
                      <textarea aria-label="Page markdown" value={editing} onChange={(e) => setEditing(e.target.value)}
                        className="h-[60vh] w-full rounded-lg border border-line bg-raised p-3 font-mono text-sm text-ink" />
                      <div className="mt-2 flex gap-2">
                        <button type="button" className={btnPrimary} disabled={busy} onClick={save}>Save</button>
                        <button type="button" className={btnSecondary} disabled={busy} onClick={() => setEditing(null)}>Cancel</button>
                      </div>
                    </div>
                  ) : (
                    <WikiMarkdown markdown={page.markdown} projectId={id} known={known} />
                  )}

                  {(page.backlinks.length > 0 || page.papers.length > 0) && editing === null ? (
                    <footer className="mt-8 grid gap-6 border-t border-line pt-4 text-sm sm:grid-cols-2">
                      {page.backlinks.length > 0 ? (
                        <div>
                          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-ink-3">Linked from</h3>
                          <ul className="space-y-0.5">
                            {page.backlinks.map((b) => (
                              <li key={b.slug}><Link className="text-accent hover:underline" to={`/projects/${id}/wiki/${b.slug}`}>{b.title}</Link></li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                      {page.papers.length > 0 ? (
                        <div>
                          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-ink-3">Papers cited</h3>
                          <ul className="space-y-0.5">
                            {page.papers.map((p) => (
                              <li key={p.id}><Link className="text-ink-2 hover:text-accent" to={`/paper/${p.id}`}>{p.title}{p.year ? ` (${p.year})` : ""}</Link></li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </footer>
                  ) : null}
                </>
              )}
            </article>
          </div>
        </>
      )}
    </div>
  );
}
