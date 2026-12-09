import { useEffect, useState } from "react";
import { fetchFeedEnabled, fetchFeedOverlay, type FeedOverlay } from "./explorerApi";

const POLL_MS = 4000, MAX_POLLS = 30;
const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** Whether the optional feed is on (the layer's toggle is hidden otherwise). False until the answer is in. */
export function useFeedEnabled(): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    let live = true;
    fetchFeedEnabled().then((v) => { if (live) setOn(v); });
    return () => { live = false; };
  }, []);
  return on;
}

export interface FeedLayerState {
  /** off: layer not asked for; loading; ready; building: the map is being recomputed (polls); unavailable; error */
  status: "off" | "loading" | "ready" | "building" | "unavailable" | "error";
  data: FeedOverlay | null;
}

const OFF: FeedLayerState = { status: "off", data: null };

/** The feed layer's data for the chosen window and score floor; refetched when they change, polled while the
 * backend says `building`. Nothing is requested while `active` is false. The previous answer stays in `data`
 * while a new one loads, so the layer does not blink. */
export function useFeedOverlay(active: boolean, days: number, minScore: number): FeedLayerState {
  const key = `${days}|${minScore}`;
  const [state, setState] = useState<FeedLayerState & { key: string }>({ key: "", status: "loading", data: null });
  useEffect(() => {
    if (!active) return;
    let live = true;
    (async () => {
      for (let tries = 0; live; tries++) {
        const d = await fetchFeedOverlay(days, minScore);
        if (!live) return;
        if (!d) { setState({ key, status: "error", data: null }); return; }
        if (d.state === "ready") { setState({ key, status: "ready", data: d }); return; }
        if (d.state === "unavailable" || tries >= MAX_POLLS) { setState({ key, status: d.state === "building" ? "building" : "unavailable", data: d }); return; }
        setState({ key, status: "building", data: d });
        await wait(POLL_MS);
      }
    })();
    return () => { live = false; };
  }, [active, days, minScore, key]);
  if (!active) return OFF;
  if (state.key !== key) return { status: "loading", data: state.data };
  return { status: state.status, data: state.data };
}
