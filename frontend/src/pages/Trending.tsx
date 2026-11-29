import { useCallback, useEffect, useState } from "react";
import { addFeedItem, dismissFeedItem, getFeedStatus, getTrending, pullTrending, rateFeedItem } from "../api/feed";
import type { FeedItem, TrendingInterval, TrendingItem, TrendingList } from "../api/feed";
import { listProjects } from "../api/client";
import FeedRow from "../components/feed/FeedRow";
import { formatDate } from "../components/insights/format";
import { EmptyState, ErrorNote, PageHeader, Spinner, btnPrimary, errorMessage, inputCls } from "../components/insights/ui";

const INTERVALS: TrendingInterval[] = ["3 Days", "7 Days", "30 Days", "90 Days", "All time"];

/** alphaXiv's trending papers, pulled with one button, each with its fit to the library and its closest papers there. */
export default function Trending() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [interval, setIntervalChoice] = useState<TrendingInterval>("7 Days");
  const [list, setList] = useState<TrendingList | null>(null);
  const [items, setItems] = useState<TrendingItem[]>([]);
  const [projects, setProjects] = useState<{ id: string; name: string }[]>([]);
  const [pulling, setPulling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  useEffect(() => {
    getFeedStatus().then((s) => setEnabled(s.enabled)).catch((e) => setError(errorMessage(e, "Could not reach the server")));
    listProjects().then(setProjects).catch(() => undefined);
  }, []);

  const show = (l: TrendingList) => {
    setList(l);
    setItems(l.items);
  };

  const load = useCallback(() => {
    setError(null);
    getTrending(interval).then(show).catch((e) => setError(errorMessage(e, "Could not load the trending list")));
  }, [interval]);

  useEffect(() => {
    if (enabled) load();
  }, [enabled, load]);

  const pull = async () => {
    setPulling(true);
    setError(null);
    try {
      const l = await pullTrending(interval);
      show(l);
      if (l.pull?.error) setError(l.pull.error);
    } catch (e) {
      setError(errorMessage(e, "Could not pull the trending list"));
    } finally {
      setPulling(false);
    }
  };

  const patch = (id: string, over: Partial<TrendingItem>) =>
    setItems((prev) => prev.map((x) => (x.id === id ? { ...x, ...over } : x)));

  const act = async (item: FeedItem, fn: () => Promise<Partial<TrendingItem>>, what: string) => {
    setBusyId(item.id);
    setError(null);
    try {
      patch(item.id, await fn());
    } catch (e) {
      setError(errorMessage(e, what));
    } finally {
      setBusyId(null);
    }
  };

  const header = (
    <PageHeader
      title="Trending"
      description="What is trending on alphaXiv, with how well each paper fits your library and the closest papers you already have."
    />
  );

  if (enabled === false) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        {header}
        <EmptyState title="The paper feed is switched off">Trending uses the paper feed: set PAPER_FEED=true on the server.</EmptyState>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      {header}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-raised p-3">
        <p className="text-sm text-ink-2">
          {list?.pulled_at ? <>Pulled {formatDate(list.pulled_at)} &middot; {list.total} papers</> : "Not pulled yet"}
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-sm text-ink-2">
            Window
            <select value={interval} onChange={(e) => setIntervalChoice(e.target.value as TrendingInterval)} className={inputCls}>
              {INTERVALS.map((i) => <option key={i} value={i}>{i}</option>)}
            </select>
          </label>
          <button type="button" className={btnPrimary} disabled={pulling || !enabled} onClick={() => void pull()}>
            {pulling ? "Pulling" : "Pull trending from alphaXiv"}
          </button>
        </div>
      </div>

      {error ? <div className="mb-3"><ErrorNote message={error} /></div> : null}
      {enabled === null || (list === null && !error) ? <Spinner label="Loading" /> : null}
      {pulling ? <Spinner label="Fetching and ranking the trending papers" /> : null}

      {list && items.length === 0 && !pulling ? (
        <EmptyState title="Nothing pulled for this window">Press the button to fetch alphaXiv's trending list.</EmptyState>
      ) : null}

      {items.length > 0 ? (
        <ol className="space-y-3" aria-label="Trending papers">
          {items.map((it) => (
            <li key={it.id} className="flex gap-3">
              <div className="w-10 shrink-0 pt-4 text-right">
                <div className="text-sm font-semibold tabular-nums text-ink">#{it.rank}</div>
                {it.votes != null ? <div className="text-[11px] tabular-nums text-ink-3" title="alphaXiv votes">▲ {it.votes}</div> : null}
              </div>
              <ul className="min-w-0 flex-1">
                <FeedRow
                  item={it}
                  projects={projects}
                  busy={busyId === it.id}
                  onRate={(item, value) => void act(item, async () => { await rateFeedItem(item.id, value); return { my_label: value }; }, "Could not save your rating")}
                  onDismiss={(item) => void act(item, async () => { await dismissFeedItem(item.id); return { my_label: 0 }; }, "Could not dismiss the paper")}
                  onAdd={(item, projectId) => void act(item, async () => {
                    const r = await addFeedItem(item.id, projectId);
                    return { in_library: true, library_paper_id: r.paper_id, my_label: 1 };
                  }, "Could not add the paper")}
                />
              </ul>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}
