import { useState } from "react";
import { IDEA_MAX, IDEA_MIN, MAX_IDEAS } from "./explorerApi";
import type { FeedLayerState } from "./useExplorer";
import { EXPLORER_LIMITS, type ExplorerSettings } from "./explorerSettings";
import { feedCountText, type Idea } from "./overlay";

const sectionLabel = "text-[10px] font-semibold uppercase tracking-wide text-ink-3";

function MiniSlider({ label, value, min, max, step, show, onChange }: {
  label: string; value: number; min: number; max: number; step: number; show: string; onChange: (v: number) => void;
}) {
  return (
    <label className="block">
      <span className="flex justify-between text-xs text-ink-2"><span>{label}</span><span className="tabular-nums text-ink-3">{show}</span></span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))}
        className="mt-1 w-full accent-[#7c3aed]" />
    </label>
  );
}

/** Settings section of the feed layer. Rendered only when the instance has the feed on. */
export function FeedLayerSection({ settings, days, minScore, onToggle, onDays, onMinScore, state }: {
  settings: ExplorerSettings; days: number; minScore: number;
  onToggle: (on: boolean) => void; onDays: (n: number) => void; onMinScore: (n: number) => void;
  state: FeedLayerState;
}) {
  const d = state.data;
  return (
    <section className="space-y-2" aria-label="Feed layer">
      <h2 className={sectionLabel}>Feed layer</h2>
      <label className="flex items-center gap-2 text-xs text-ink-2">
        <input type="checkbox" checked={settings.feed} onChange={(e) => onToggle(e.target.checked)} className="accent-[#7c3aed]" />
        <span aria-hidden="true" className="text-accent">&#9671;</span>
        Show feed candidates
      </label>
      {settings.feed && (
        <>
          <MiniSlider label="Published in the last" value={days} min={EXPLORER_LIMITS.feedDays[0]} max={EXPLORER_LIMITS.feedDays[1]} step={1}
            show={`${days} day${days === 1 ? "" : "s"}`} onChange={onDays} />
          <MiniSlider label="Minimum score" value={minScore} min={0} max={1} step={0.05}
            show={minScore === 0 ? "off" : minScore.toFixed(2)} onChange={onMinScore} />
          {state.status === "loading" && <p className="text-[11px] text-ink-3" role="status">Loading candidates…</p>}
          {state.status === "building" && <p className="text-[11px] text-ink-3" role="status">The map is being recomputed; candidates appear when it is done.</p>}
          {(state.status === "unavailable" || state.status === "error") && (
            <p className="text-[11px] text-ink-3" role="status">{d?.reason ? `Not available: ${d.reason}.` : "The feed layer could not be loaded."}</p>
          )}
          {state.status === "ready" && d && <p className="text-[11px] text-ink-2" role="status">{feedCountText(d)}</p>}
          {minScore > 0 && d?.scoring.note && <p className="text-[11px] text-amber">{d.scoring.note} The score floor is ignored until then.</p>}
          {minScore > 0 && d?.scoring.applied && <p className="text-[11px] text-ink-3">Only candidates of your ranked digest are shown.</p>}
        </>
      )}
      <p className="text-[11px] text-ink-3">
        Positions of overlay points are approximate: a candidate is drawn at the average position of its closest library papers
        (the map cannot be refitted for new points). A candidate with no close library paper is not drawn.
      </p>
    </section>
  );
}

const STATUS = { unread: "unread", reading: "reading", read: "read" } as const;

/** "Place an idea on the map": a text box, the placed ideas and each idea's nearest library papers. */
export function IdeaSection({ ideas, onPlace, onRemove, onOpenPaper }: {
  ideas: Idea[];
  /** Resolves to an error message, or null when the idea was placed. */
  onPlace: (text: string) => Promise<string | null>;
  onRemove: (key: string) => void;
  onOpenPaper: (id: string) => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const n = text.trim().length;
  const full = ideas.length >= MAX_IDEAS;
  const ok = n >= IDEA_MIN && n <= IDEA_MAX && !full && !busy;
  const submit = async () => {
    if (!ok) return;
    setBusy(true); setError(null);
    const err = await onPlace(text).catch(() => "Could not place the idea.");
    setBusy(false);
    if (err) setError(err); else setText("");
  };
  return (
    <section className="space-y-2" aria-label="Place an idea">
      <h2 className={sectionLabel}>Place an idea on the map</h2>
      <label className="block">
        <span className="sr-only">Title and abstract of the idea</span>
        <textarea value={text} onChange={(e) => setText(e.target.value.slice(0, IDEA_MAX + 1))} rows={4} maxLength={IDEA_MAX + 1}
          placeholder="Paste a title and an abstract, or describe a paper you wish existed"
          className="w-full border border-line rounded px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 focus:outline-none focus:ring-2 focus:ring-violet-300 resize-y" />
      </label>
      <div className="flex items-center gap-2">
        <button type="button" disabled={!ok} onClick={submit}
          className="h-7 px-3 text-xs bg-accent text-white rounded-lg hover:bg-violet-700 disabled:opacity-50">
          {busy ? "Placing…" : "Place on map"}
        </button>
        <span className={`text-[11px] tabular-nums ${n > IDEA_MAX ? "text-coral" : "text-ink-3"}`}>{n.toLocaleString("en-US")} / {IDEA_MAX.toLocaleString("en-US")}</span>
      </div>
      {n > 0 && n < IDEA_MIN && <p className="text-[11px] text-ink-3">At least {IDEA_MIN} characters.</p>}
      {full && <p className="text-[11px] text-ink-3">{MAX_IDEAS} ideas are on the map; remove one to add another.</p>}
      {error && <p role="alert" className="text-[11px] text-coral">{error}</p>}
      <p className="text-[11px] text-ink-3">
        The text is embedded for this request only: it is not stored on the server and not kept in the address, and it is gone when you leave the page.
        The star is drawn at the average position of its closest library papers, so it is approximate.
      </p>
      {ideas.length > 0 && (
        <ul className="space-y-2" aria-label="Ideas on the map">
          {ideas.map((idea, i) => (
            <li key={idea.key} className="rounded-lg border border-line-s bg-base px-2.5 py-2">
              <div className="flex items-start gap-2">
                <span aria-hidden="true" className="text-accent leading-4">&#9733;</span>
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium text-ink">{idea.label}</p>
                  <p className="text-[11px] text-ink-3 truncate" title={idea.preview}>{idea.preview}</p>
                </div>
                <button type="button" onClick={() => onRemove(idea.key)} aria-label={`Remove ${idea.label}`}
                  className="h-5 w-5 text-ink-3 hover:text-coral rounded">&times;</button>
              </div>
              {!idea.placed && <p className="mt-1 text-[11px] text-amber">Not drawn: no library paper is similar enough. The closest are listed.</p>}
              {idea.neighbours.length > 0 && (
                <details className="mt-1.5" open={i === 0}>
                  <summary className="cursor-pointer text-[11px] text-ink-2">Closest library papers ({idea.neighbours.length})</summary>
                  <ol className="mt-1 space-y-1">
                    {idea.neighbours.map((nb) => (
                      <li key={nb.id} className="flex items-baseline gap-1.5 text-[11px]">
                        <span className="tabular-nums text-ink-3 shrink-0">{nb.score.toFixed(2)}</span>
                        <button type="button" onClick={() => onOpenPaper(nb.id)} className="text-left text-ink-2 hover:text-accent line-clamp-2">{nb.title || nb.id}</button>
                        <span className="text-ink-3 shrink-0">{[nb.year, STATUS[nb.status]].filter(Boolean).join(" · ")}</span>
                      </li>
                    ))}
                  </ol>
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
