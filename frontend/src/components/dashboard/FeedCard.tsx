import { useState, type CSSProperties } from "react";
import type { FeedPoint } from "./explorerApi";
import { feedMeta } from "./overlay";

/** Hover card of a feed candidate on the map: title, authors, date, source, and what you can do with it.
 * Unlike the paper tooltip it takes the pointer, so its buttons can be pressed. */
export default function FeedCard({ point, added, onAdd, style, onPointerEnter, onPointerLeave }: {
  point: FeedPoint; added: boolean; onAdd?: (f: FeedPoint) => Promise<void>; style: CSSProperties;
  onPointerEnter?: () => void; onPointerLeave?: () => void;
}) {
  const [state, setState] = useState<"idle" | "adding" | "error">("idle");
  const owned = added || !!point.lib;
  const add = async () => {
    if (!onAdd) return;
    setState("adding");
    try { await onAdd(point); setState("idle"); } catch { setState("error"); }
  };
  const safeUrl = /^https?:\/\//i.test(point.u) ? point.u : null;
  return (
    <div role="group" aria-label="Feed candidate" data-testid="feed-card" style={style}
      onPointerEnter={onPointerEnter} onPointerLeave={onPointerLeave}
      className="absolute z-10 w-64 rounded-lg bg-raised border border-line shadow-lg px-2.5 py-2">
      <p className="text-[10px] font-semibold uppercase tracking-wide text-accent">Feed candidate</p>
      <p className="mt-0.5 text-xs font-medium text-ink line-clamp-3">{point.t}</p>
      <p className="mt-0.5 text-[11px] text-ink-2 line-clamp-2">{feedMeta(point)}</p>
      {point.sc !== null && <p className="text-[11px] text-ink-3">Score {point.sc.toFixed(2)}</p>}
      <div className="mt-2 flex items-center gap-1.5">
        {owned ? (
          <span className="text-[11px] text-ink-3">{added && !point.lib ? "Added to your library" : "Already in your library"}</span>
        ) : onAdd ? (
          <button type="button" onClick={add} disabled={state === "adding"}
            className="h-6 px-2 text-[11px] bg-accent text-white rounded-lg hover:bg-violet-700 disabled:opacity-50">
            {state === "adding" ? "Adding…" : "Add to library"}
          </button>
        ) : null}
        {safeUrl && (
          <a href={safeUrl} target="_blank" rel="noopener noreferrer"
            className="h-6 px-2 inline-flex items-center text-[11px] border border-line text-ink-2 rounded-lg hover:border-accent-border hover:text-accent">
            Open ↗
          </a>
        )}
      </div>
      {state === "error" && <p role="alert" className="mt-1 text-[11px] text-coral">Could not add this paper.</p>}
    </div>
  );
}
