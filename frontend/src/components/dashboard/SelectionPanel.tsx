import { useEffect, useMemo, useState } from "react";
import type { MapCluster } from "./api";
import {
  CONFIRM_ABOVE, addPapersToProject, createProjectNamed, fetchBibtex, listProjectsLite, needsConfirm, tagPapers, type FeedPoint,
} from "./explorerApi";
import { CHAT_MAX_PAPERS, LIST_PAGE, composition, plural, titlesText, type SelPaper } from "./selection";

const sectionLabel = "text-[10px] font-semibold uppercase tracking-wide text-ink-3";
const btn = "h-7 px-2.5 text-xs border border-line text-ink-2 rounded-lg hover:border-accent-border hover:text-accent disabled:opacity-50 bg-raised";
const btnPrimary = "h-7 px-2.5 text-xs bg-accent text-white rounded-lg hover:bg-violet-700 disabled:opacity-50";
const input = "h-7 w-full px-2 rounded-lg border border-line bg-raised text-xs text-ink placeholder:text-ink-3 focus:outline-none focus:ring-2 focus:ring-violet-300";
const STATUS = { unread: "unread", reading: "reading", read: "read" } as const;

/** A button that asks once more before it acts on more than CONFIRM_ABOVE papers. */
export function Confirmable({ label, count, onRun, disabled, primary }: {
  label: string; count: number; onRun: () => void | Promise<void>; disabled?: boolean; primary?: boolean;
}) {
  const [asking, setAsking] = useState(false);
  if (asking) {
    return (
      <span className="inline-flex items-center gap-1.5" role="group" aria-label="Confirm">
        <button type="button" className={btnPrimary} onClick={() => { setAsking(false); void onRun(); }}>
          Confirm: {plural(count, "paper")}
        </button>
        <button type="button" className={btn} onClick={() => setAsking(false)}>Cancel</button>
      </span>
    );
  }
  return (
    <button type="button" className={primary ? btnPrimary : btn} disabled={disabled}
      onClick={() => (needsConfirm(count) ? setAsking(true) : void onRun())}>
      {label}
    </button>
  );
}

type Note = { ok: boolean; text: string } | null;

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

async function copy(text: string) {
  await navigator.clipboard.writeText(text);
}

export default function SelectionPanel({ papers, feed, clusters, addedFeed, onAddFeed, onOpenPaper, onClear, onAskChat, className = "" }: {
  papers: SelPaper[];
  feed: FeedPoint[];
  clusters: Pick<MapCluster, "id" | "label" | "color" | "muted">[];
  addedFeed?: ReadonlySet<string>;
  onAddFeed?: (f: FeedPoint) => Promise<void>;
  onOpenPaper: (id: string) => void;
  onClear: () => void;
  /** Opens the knowledge chat with the papers attached (at most CHAT_MAX_PAPERS). */
  onAskChat: (papers: SelPaper[]) => void;
  className?: string;
}) {
  const [shown, setShown] = useState(LIST_PAGE);
  const [note, setNote] = useState<Note>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [projects, setProjects] = useState<{ id: string; name: string }[]>([]);
  const [projectId, setProjectId] = useState("");
  const [newName, setNewName] = useState("");
  const [tag, setTag] = useState("");
  const ids = useMemo(() => papers.map((p) => p.id), [papers]);
  const mix = useMemo(() => composition(papers, clusters), [papers, clusters]);
  const n = papers.length;

  useEffect(() => {
    let live = true;
    listProjectsLite().then((l) => { if (live && Array.isArray(l)) setProjects(l); }).catch(() => undefined);
    return () => { live = false; };
  }, []);

  const run = async (what: string, fn: () => Promise<Note>) => {
    setBusy(what); setNote(null);
    try { setNote(await fn()); } catch (e) { setNote({ ok: false, text: e instanceof Error ? e.message : "Something went wrong" }); } finally { setBusy(null); }
  };

  const addToProject = () => run("project", async () => {
    let pid = projectId, name = projects.find((p) => p.id === projectId)?.name ?? "";
    if (projectId === "__new") {
      const made = await createProjectNamed(newName.trim());
      pid = made.id; name = made.name;
      setProjects((l) => [...l, { id: made.id, name: made.name }]); setProjectId(made.id); setNewName("");
    }
    const failed = await addPapersToProject(pid, ids, (d) => setNote({ ok: true, text: `Adding… ${d} of ${n}` }));
    return failed ? { ok: false, text: `Added ${n - failed} of ${plural(n, "paper")} to ${name}; ${failed} failed.` }
      : { ok: true, text: `Added ${plural(n, "paper")} to ${name}.` };
  });
  const tagAll = () => run("tag", async () => {
    const name = tag.trim();
    const failed = await tagPapers(name, ids, (d) => setNote({ ok: true, text: `Tagging… ${d} of ${n}` }));
    setTag("");
    return failed ? { ok: false, text: `Tagged ${n - failed} of ${plural(n, "paper")} with "${name}"; ${failed} failed.` }
      : { ok: true, text: `Tagged ${plural(n, "paper")} with "${name}".` };
  });
  const bib = (mode: "copy" | "file") => run("bib", async () => {
    const text = await fetchBibtex(ids.slice(0, 5000));
    if (mode === "file") { download("selection.bib", text); return { ok: true, text: "Saved selection.bib." }; }
    await copy(text);
    return { ok: true, text: "BibTeX copied." };
  });
  const titles = () => run("titles", async () => { await copy(titlesText(papers)); return { ok: true, text: `Copied ${plural(n, "title")}.` }; });

  const canProject = !!projectId && (projectId !== "__new" || newName.trim().length > 0) && busy === null;
  const chatCount = Math.min(n, CHAT_MAX_PAPERS);

  return (
    <aside aria-label="Selection" data-testid="selection-panel" className={`flex flex-col min-h-0 bg-raised ${className}`}>
      <div className="flex items-start justify-between gap-2 p-4 pb-2">
        <div>
          <h2 className="text-sm font-semibold text-ink">{n === 0 && feed.length > 0 ? `${plural(feed.length, "feed candidate")} selected` : `${plural(n, "paper")} selected`}</h2>
          {n > 0 && feed.length > 0 && <p className="text-xs text-ink-3">and {plural(feed.length, "feed candidate")}</p>}
        </div>
        <button type="button" className={btn} onClick={onClear} title="Clear the selection (Esc)">Clear</button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto px-4 pb-4 space-y-4 text-sm">
        {n > 0 && (
          <section aria-label="Clusters in the selection" className="space-y-1">
            <h3 className={sectionLabel}>Clusters</h3>
            <ul className="space-y-1">
              {mix.slice(0, 6).map((m) => (
                <li key={m.id} className="text-[11px]">
                  <div className="flex items-center gap-1.5 text-ink-2">
                    <span className="inline-block w-2 h-2 rounded-full shrink-0" style={{ background: m.color }} />
                    <span className={`truncate ${m.muted ? "text-ink-3" : ""}`}>{m.label}</span>
                    <span className="ml-auto tabular-nums text-ink-3">{m.count}</span>
                  </div>
                  <div className="mt-0.5 h-1 rounded-full bg-line-s"><div className="h-1 rounded-full" style={{ width: `${Math.max(2, m.share * 100)}%`, background: m.color }} /></div>
                </li>
              ))}
              {mix.length > 6 && <li className="text-[11px] text-ink-3">and {mix.length - 6} more</li>}
            </ul>
          </section>
        )}

        {n > 0 && (
          <section aria-label="Actions" className="space-y-3">
            <h3 className={sectionLabel}>Actions</h3>
            {needsConfirm(n) && <p className="text-[11px] text-ink-3">More than {CONFIRM_ABOVE} papers: each action asks once more.</p>}

            <div className="space-y-1.5">
              <label className="block text-xs text-ink-2" htmlFor="sel-project">Add to project</label>
              <select id="sel-project" value={projectId} onChange={(e) => setProjectId(e.target.value)}
                className="h-7 w-full rounded-lg border border-line bg-raised text-xs text-ink-2 px-1.5 focus:outline-none focus:ring-2 focus:ring-violet-300">
                <option value="">Choose a project…</option>
                {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                <option value="__new">New project…</option>
              </select>
              {projectId === "__new" && (
                <input className={input} aria-label="New project name" placeholder="Project name" value={newName} onChange={(e) => setNewName(e.target.value)} />
              )}
              <Confirmable primary label={`Add ${plural(n, "paper")}`} count={n} disabled={!canProject} onRun={addToProject} />
            </div>

            <div className="space-y-1.5">
              <label className="block text-xs text-ink-2" htmlFor="sel-tag">Tag</label>
              <input id="sel-tag" className={input} placeholder="Tag name" value={tag} onChange={(e) => setTag(e.target.value)} />
              <Confirmable label={`Tag ${plural(n, "paper")}`} count={n} disabled={!tag.trim() || busy !== null} onRun={tagAll} />
            </div>

            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Export">
              <Confirmable label="Copy BibTeX" count={n} disabled={busy !== null} onRun={() => bib("copy")} />
              <Confirmable label="Download .bib" count={n} disabled={busy !== null} onRun={() => bib("file")} />
              <Confirmable label="Copy titles" count={n} disabled={busy !== null} onRun={titles} />
            </div>

            <div className="space-y-1">
              <button type="button" className={btn} onClick={() => onAskChat(papers)}>Ask the chat about this group</button>
              {n > CHAT_MAX_PAPERS && (
                <p className="text-[11px] text-ink-3">The chat takes {CHAT_MAX_PAPERS} papers at a time: the {chatCount} closest to the middle of the group are attached.</p>
              )}
            </div>
            {note && <p role="status" className={`text-[11px] ${note.ok ? "text-ink-2" : "text-coral"}`}>{note.text}</p>}
          </section>
        )}

        {n > 0 && (
          <section aria-label="Papers" className="space-y-1">
            <h3 className={sectionLabel}>Papers</h3>
            <ul className="space-y-1">
              {papers.slice(0, shown).map((p) => (
                <li key={p.id} className="flex items-baseline gap-1.5 text-xs">
                  <button type="button" onClick={() => onOpenPaper(p.id)} className="text-left text-ink-2 hover:text-accent line-clamp-2">{p.title || p.id}</button>
                  <span className="ml-auto shrink-0 text-[11px] text-ink-3">{[p.year, STATUS[p.status]].filter(Boolean).join(" · ")}</span>
                </li>
              ))}
            </ul>
            {n > shown && (
              <button type="button" className={btn} onClick={() => setShown((s) => s + LIST_PAGE)}>
                Show more ({plural(n - shown, "paper")} left)
              </button>
            )}
          </section>
        )}

        {feed.length > 0 && (
          <section aria-label="Feed candidates in the selection" className="space-y-1">
            <h3 className={sectionLabel}>Feed candidates</h3>
            <p className="text-[11px] text-ink-3">Not in your library: the actions above do not apply to them.</p>
            <ul className="space-y-1.5">
              {feed.slice(0, shown).map((f) => {
                const owned = !!f.lib || !!addedFeed?.has(f.id);
                return (
                  <li key={f.id} className="text-xs">
                    <a href={/^https?:\/\//i.test(f.u) ? f.u : undefined} target="_blank" rel="noopener noreferrer" className="text-ink-2 hover:text-accent line-clamp-2">{f.t}</a>
                    <div className="flex items-center gap-2 text-[11px] text-ink-3">
                      <span>{f.d}</span>
                      {owned ? <span>in your library</span> : onAddFeed ? (
                        <button type="button" className="text-accent hover:underline" onClick={() => { void onAddFeed(f).catch(() => undefined); }}>Add to library</button>
                      ) : null}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        )}
      </div>
    </aside>
  );
}
