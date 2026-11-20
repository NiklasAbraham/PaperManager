/** The canvas engine's explorer paths against a recording 2D context: overlay drawing, lasso / box selection,
 * normal mode untouched. jsdom has no canvas, so getContext returns a fake that logs every call. */
import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import TopicMap from "./TopicMap";
import type { MapPoint, TopicMapData } from "./api";
import type { FeedPoint } from "./explorerApi";
import { ACCENT, type MapOverlay } from "./overlay";

type Call = { op: string; args: unknown[]; fill?: unknown; stroke?: unknown };
let log: Call[] = [];
let frames: FrameRequestCallback[] = [];
/** Runs the queued animation frames (the engine repaints on requestAnimationFrame). */
const flush = () => act(() => { const q = frames.splice(0); q.forEach((cb) => cb(0)); });

function fakeContext() {
  const state: Record<string, unknown> = {};
  return new Proxy({}, {
    get(_t, prop: string) {
      if (prop in state) return state[prop];
      if (prop === "measureText") return (t: string) => ({ width: t.length * 6 });
      if (prop === "createRadialGradient" || prop === "createLinearGradient") return () => ({ addColorStop: () => undefined });
      if (prop === "getImageData") return () => ({ data: new Uint8ClampedArray(4) });
      return (...args: unknown[]) => { log.push({ op: prop, args, fill: state.fillStyle, stroke: state.strokeStyle }); };
    },
    set(_t, prop: string, v) { state[prop] = v; return true; },
  });
}

const W = 800, H = 600, PAD_X = 20, PAD_Y = 18;
// unfitted placement of a unit-square point into the card (TopicMap's `place` with fit off)
const at = (x: number, y: number) => ({ x: PAD_X + x * (W - 2 * PAD_X), y: PAD_Y + y * (H - 2 * PAD_Y) });

const pt = (id: string, x: number, y: number, o: Partial<MapPoint> = {}): MapPoint => ({ id, x, y, c: 0, t: `Paper ${id}`, r: 0, p: [], topic: null, ...o });
const data: TopicMapData = {
  state: "ready",
  points: [pt("a", 0.2, 0.2), pt("b", 0.25, 0.3), pt("c", 0.8, 0.8), pt("d", 0.75, 0.2), pt("ref", 0.22, 0.25, { r: 1 })],
  clusters: [{ id: 0, label: "Cluster zero", color: "#2a78d6", x: 0.5, y: 0.5, size: 5, library: 4 }],
  projects: [],
};
const feedPoint = (id: string, x: number, y: number, nn: string | null = "a"): FeedPoint =>
  ({ id, x, y, t: `Candidate ${id}`, a: ["Ada Example"], d: "2026-11-19", s: "arxiv", u: "https://example.invalid/" + id, lib: null, sc: null, nn });

beforeEach(() => {
  log = [];
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => fakeContext() as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(W);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(H);
  frames = [];
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => { frames.push(cb); return frames.length; });
  vi.stubGlobal("cancelAnimationFrame", () => undefined);
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const canvas = (c: HTMLElement) => c.querySelector("canvas") as HTMLCanvasElement;
const ops = (name: string) => log.filter((c) => c.op === name);

function drag(cv: HTMLCanvasElement, from: { x: number; y: number }, to: { x: number; y: number }, via: { x: number; y: number }[] = [], init: object = {}) {
  fireEvent.pointerDown(cv, { clientX: from.x, clientY: from.y, button: 0, pointerId: 1, ...init });
  for (const p of [...via, to]) fireEvent.pointerMove(cv, { clientX: p.x, clientY: p.y, pointerId: 1, ...init });
  fireEvent.pointerUp(cv, { clientX: to.x, clientY: to.y, button: 0, pointerId: 1, ...init });
}

/** Renders and paints once (flushes the queued frame). */
function show(ui: React.ReactElement) {
  const r = render(ui);
  flush();
  return r;
}

describe("overlay drawing", () => {
  it("draws feed candidates as closed diamonds, one per visible candidate, outlined in the nearest paper's colour", () => {
    const overlay: MapOverlay = { feed: [feedPoint("f1", 0.4, 0.4), feedPoint("f2", 0.6, 0.6), feedPoint("f3", 0.5, 0.2, null)], ideas: [] };
    show(<TopicMap data={data} overlay={overlay} />);
    const diamonds = ops("closePath");
    expect(diamonds).toHaveLength(3);
    const outlines = ops("stroke").filter((c) => typeof c.stroke === "string" && (c.stroke as string).startsWith("rgba(42,120,214"));
    expect(outlines.length).toBeGreaterThan(0);                                   // cluster colour of paper "a"
    expect(ops("stroke").some((c) => typeof c.stroke === "string" && (c.stroke as string).startsWith("rgba(124,58,237"))).toBe(true);   // candidate without a neighbour: accent
  });

  it("draws no overlay without data, and a feed layer does not touch the dots", () => {
    show(<TopicMap data={data} />);
    expect(ops("closePath")).toHaveLength(0);
    expect(ops("strokeText").filter((c) => String(c.args[0]).startsWith("Idea"))).toHaveLength(0);
  });

  it("draws a placed idea as a star with lines to its neighbours and its label; an unplaced one is not drawn", () => {
    const neighbours = [{ id: "a", score: 0.9, x: 0.2, y: 0.2, title: "Paper a", year: 2024, status: "read" as const },
      { id: "b", score: 0.8, x: 0.25, y: 0.3, title: "Paper b", year: 2023, status: "unread" as const }];
    const idea = { key: "k1", label: "Idea 1", placed: true, x: 0.22, y: 0.25, mode: "document" as const, neighbours, preview: "x" };
    show(<TopicMap data={data} overlay={{ feed: [], ideas: [idea, { ...idea, key: "k2", label: "Idea 2", placed: false }] }} />);
    expect(ops("strokeText").map((c) => c.args[0])).toContain("Idea 1");
    expect(ops("strokeText").map((c) => c.args[0])).not.toContain("Idea 2");
    const s = at(0.22, 0.25), a = at(0.2, 0.2);
    const lines = log.filter((c, i) => c.op === "moveTo" && Math.abs((c.args[0] as number) - s.x) < 0.01
      && Math.abs((c.args[1] as number) - s.y) < 0.01 && log[i + 1]?.op === "lineTo");
    expect(lines).toHaveLength(2);
    const toA = log.find((c, i) => c.op === "lineTo" && log[i - 1]?.op === "moveTo" && Math.abs((c.args[0] as number) - a.x) < 0.01);
    expect(toA).toBeTruthy();
    expect(log.some((c) => c.op === "fill" && c.fill === ACCENT)).toBe(true);     // the star
  });

  it("highlights the selected papers with a ring and fades the rest", () => {
    show(<TopicMap data={data} selected={new Set(["b"])} />);
    const rings = ops("stroke").filter((c) => c.stroke === ACCENT);
    expect(rings).toHaveLength(1);
    expect(log.some((c) => c.op === "drawImage")).toBe(true);
  });

  it("the export painter includes the overlay but not the hover or the lasso", () => {
    const api: { current: import("./TopicMap").TopicMapApi | null } = { current: null };
    show(<TopicMap data={data} apiRef={api} overlay={{ feed: [feedPoint("f1", 0.4, 0.4)], ideas: [] }} />);
    log = [];
    const g = fakeContext() as unknown as CanvasRenderingContext2D;
    act(() => api.current!.paintView(g));
    expect(ops("closePath")).toHaveLength(1);
  });
});

describe("select tool", () => {
  const sel = () => vi.fn();

  it("a lasso around two dots selects them (not the reference inside it, not the dot outside)", () => {
    const onSelect = sel(), onOpenPaper = vi.fn();
    const { container } = show(<TopicMap data={data} selectTool="lasso" onSelect={onSelect} onOpenPaper={onOpenPaper} />);
    const A = at(0.2, 0.2), B = at(0.25, 0.3);
    const m = 40;
    drag(canvas(container), { x: A.x - m, y: A.y - m }, { x: A.x - m, y: B.y + m }, [
      { x: B.x + m, y: A.y - m }, { x: B.x + m, y: B.y + m }]);
    expect(onSelect).toHaveBeenCalledTimes(1);
    const [hit, additive] = onSelect.mock.calls[0];
    expect(hit.papers.sort()).toEqual(["a", "b"]);
    expect(hit.feed).toEqual([]);
    expect(hit.click).toBe(false);
    expect(additive).toBe(false);
    expect(onOpenPaper).not.toHaveBeenCalled();
  });

  it("a box does the same from two corners, and shift reports additive", () => {
    const onSelect = sel();
    const { container } = show(<TopicMap data={data} selectTool="box" onSelect={onSelect} />);
    const C = at(0.8, 0.8), D = at(0.75, 0.2);
    drag(canvas(container), { x: D.x - 30, y: D.y - 30 }, { x: C.x + 30, y: C.y + 30 }, [], { shiftKey: true });
    const [hit, additive] = onSelect.mock.calls[0];
    expect(hit.papers.sort()).toEqual(["c", "d"]);
    expect(additive).toBe(true);
  });

  it("selects feed candidates inside the lasso separately from papers", () => {
    const onSelect = sel();
    const overlay: MapOverlay = { feed: [feedPoint("f1", 0.22, 0.22), feedPoint("f2", 0.9, 0.9)], ideas: [] };
    const { container } = show(<TopicMap data={data} overlay={overlay} selectTool="box" onSelect={onSelect} />);
    const A = at(0.2, 0.2), B = at(0.25, 0.3);
    drag(canvas(container), { x: A.x - 40, y: A.y - 40 }, { x: B.x + 40, y: B.y + 40 });
    const [hit] = onSelect.mock.calls[0];
    expect(hit.papers.sort()).toEqual(["a", "b"]);
    expect(hit.feed).toEqual(["f1"]);
  });

  it("a plain click picks the dot under the pointer, or reports an empty click", () => {
    const onSelect = sel();
    const { container } = show(<TopicMap data={data} selectTool="lasso" onSelect={onSelect} />);
    const C = at(0.8, 0.8);
    drag(canvas(container), { x: C.x + 1, y: C.y + 1 }, { x: C.x + 1, y: C.y + 1 });
    expect(onSelect).toHaveBeenLastCalledWith({ papers: ["c"], feed: [], click: true }, false);
    drag(canvas(container), { x: 5, y: 5 }, { x: 5, y: 5 });
    expect(onSelect).toHaveBeenLastCalledWith({ papers: [], feed: [], click: true }, false);
  });

  it("the dots hidden by the title highlight are not selectable", () => {
    const onSelect = sel();
    const { container } = show(<TopicMap data={data} selectTool="box" onSelect={onSelect} highlightIds={new Set(["a"])} />);
    drag(canvas(container), { x: 0, y: 0 }, { x: W, y: H });
    expect(onSelect.mock.calls[0][0].papers).toEqual(["a"]);
  });

  it("Esc while drawing cancels the gesture; the lasso is drawn while it is held", () => {
    const onSelect = sel();
    const { container } = show(<TopicMap data={data} selectTool="lasso" onSelect={onSelect} />);
    const cv = canvas(container);
    fireEvent.pointerDown(cv, { clientX: 10, clientY: 10, button: 0, pointerId: 1 });
    fireEvent.pointerMove(cv, { clientX: 200, clientY: 20, pointerId: 1 });
    fireEvent.pointerMove(cv, { clientX: 200, clientY: 200, pointerId: 1 });
    flush();
    expect(ops("setLineDash").some((c) => (c.args[0] as number[]).length === 2)).toBe(true);
    fireEvent.keyDown(window, { key: "Escape" });
    log = [];
    fireEvent.pointerMove(cv, { clientX: 20, clientY: 200, pointerId: 1 });
    fireEvent.pointerUp(cv, { clientX: 20, clientY: 200, button: 0, pointerId: 1 });
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("touch pointers draw too, and the canvas stops scrolling the page", () => {
    const onSelect = sel();
    const { container } = show(<TopicMap data={data} selectTool="box" onSelect={onSelect} />);
    expect(canvas(container).style.touchAction).toBe("none");
    drag(canvas(container), { x: 0, y: 0 }, { x: W, y: H }, [], { pointerType: "touch" });
    expect(onSelect.mock.calls[0][0].papers.sort()).toEqual(["a", "b", "c", "d"]);
  });

  it("clicks do not open papers while the tool is on", () => {
    const onOpenPaper = vi.fn();
    const { container } = show(<TopicMap data={data} selectTool="lasso" onOpenPaper={onOpenPaper} />);
    const C = at(0.8, 0.8);
    fireEvent.click(canvas(container), { clientX: C.x, clientY: C.y });
    expect(onOpenPaper).not.toHaveBeenCalled();
  });
});

describe("normal mode is unchanged", () => {
  it("a click opens the paper under the pointer; dragging does not select", () => {
    const onSelect = vi.fn(), onOpenPaper = vi.fn();
    const { container } = show(<TopicMap data={data} onSelect={onSelect} onOpenPaper={onOpenPaper} />);
    const C = at(0.8, 0.8);
    fireEvent.click(canvas(container), { clientX: C.x, clientY: C.y });
    expect(onOpenPaper).toHaveBeenCalledWith("c");
    drag(canvas(container), { x: 10, y: 10 }, { x: 300, y: 300 });
    expect(onSelect).not.toHaveBeenCalled();
    expect(canvas(container).style.touchAction).toBe("pan-y");
  });

  it("hovering a feed candidate shows its card, and a click opens its page", () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    const f = feedPoint("f1", 0.5, 0.5);
    const { container, getByTestId, queryByTestId } = show(<TopicMap data={data} overlay={{ feed: [f], ideas: [] }} onAddFeed={vi.fn()} />);
    const P = at(0.5, 0.5);
    expect(queryByTestId("feed-card")).toBeNull();
    fireEvent.pointerMove(canvas(container), { clientX: P.x + 2, clientY: P.y, pointerType: "mouse", pointerId: 1 });
    expect(getByTestId("feed-card")).toHaveTextContent("Candidate f1");
    expect(getByTestId("feed-card")).toHaveTextContent("Add to library");
    fireEvent.click(canvas(container), { clientX: P.x + 2, clientY: P.y });
    expect(open).toHaveBeenCalledWith("https://example.invalid/f1", "_blank", "noopener,noreferrer");
  });

  it("never opens a non-http candidate url", () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    const f = { ...feedPoint("f1", 0.5, 0.5), u: "javascript:alert(1)" };
    const { container } = show(<TopicMap data={data} overlay={{ feed: [f], ideas: [] }} />);
    const P = at(0.5, 0.5);
    fireEvent.click(canvas(container), { clientX: P.x, clientY: P.y });
    expect(open).not.toHaveBeenCalled();
  });
});
