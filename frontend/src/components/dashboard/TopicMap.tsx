/* eslint-disable react-hooks/immutability -- an imperative canvas engine: `eng` is a plain mutable drawing cache (positions, layers), deliberately outside React state */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { TopicMapData } from "./api";
import { SpatialGrid, placeLabels, rgba, type LabelBox } from "./helpers";
import { pointColors, type ColorMode, type YearRange } from "./mapSettings";
import type { FeedPoint } from "./explorerApi";
import { extendPath, isClickGesture, rectPolygon, selectInPolygon, type Pt } from "./lasso";
import FeedCard from "./FeedCard";
import { ACCENT, diamondPath, feedColors, groupByColor, nearestMarker, starVertices, type MapOverlay } from "./overlay";

/** Imperative handle for the full page: zoom buttons and the PNG export painter. */
export interface TopicMapApi {
  zoomBy: (factor: number) => void;
  resetZoom: () => void;
  /** Paints the current view (zoom, dots, highlights, labels; no hover) at its on-screen size onto `g`. */
  paintView: (g: CanvasRenderingContext2D) => void;
  size: () => { w: number; h: number };
}

interface Props {
  data: TopicMapData;
  /** Project (map project id) to light up: its papers get a soft coloured bubble, the rest fade. */
  activeProjectId?: string | null;
  /** False: the map is only a picture (variant C before it is hovered). */
  interactive?: boolean;
  onOpenPaper?: (id: string) => void;
  className?: string;
  /** Keep the dots out of the top / bottom strip (the band variant floats cards there). */
  insetTop?: number;
  insetBottom?: number;
  /** Padding (px) around the dots on every side; the label strip variants keep the default. */
  pad?: number;
  /** Fit the dots (their bounding box) into the card, centred, stretch capped at 2:1; default stretches the unit square. */
  fit?: boolean;
  /** Colour rule of the dots (default: cluster). */
  colorMode?: ColorMode;
  /** Several projects at once, each with its own soft bubble (map project ids); overrides `activeProjectId`. */
  checkedProjects?: string[];
  /** Multipliers on the dot radius and alpha. */
  dotSize?: number;
  dotOpacity?: number;
  showLabels?: boolean;
  /** Cluster label font size (px). */
  labelSize?: number;
  /** Controlled reference visibility (hides the built-in "references" chip). */
  refsVisible?: boolean;
  /** Title search: ids that match; every other dot is dimmed. null = no search. */
  highlightIds?: Set<string> | null;
  /** Year extent the year colour scale spans. */
  yearRange?: YearRange | null;
  /** Show +/- zoom buttons next to "Reset zoom". */
  zoomButtons?: boolean;
  apiRef?: { current: TopicMapApi | null };
  /** Explorer: feed candidates (hollow diamonds) and pasted ideas (stars) drawn above the dots. */
  overlay?: MapOverlay | null;
  /** Explorer select tool: drag draws a lasso or a box instead of panning, and clicks do not open papers. */
  selectTool?: SelectTool;
  /** Ids of the selected library papers and feed candidates (highlighted). */
  selected?: ReadonlySet<string> | null;
  /** A lasso or box was closed (`click`: it was a plain click on one dot or marker). `additive`: shift was held. */
  onSelect?: (hit: { papers: string[]; feed: string[]; click: boolean }, additive: boolean) => void;
  /** Feed candidates already added to the library in this session (their card says so). */
  addedFeed?: ReadonlySet<string>;
  /** "Add to library" on a feed card; the card shows the result. */
  onAddFeed?: (f: FeedPoint) => Promise<void>;
}

export type SelectTool = "off" | "lasso" | "box";

const PAD_X = 20, PAD_Y = 18, MUTED_INK = "#9ca3af", MAX_ZOOM = 8, CELL = 16, HIT_RADIUS = 8;

/** Mutable drawing state (screen positions, caches); lives outside React state so mousemove costs nothing. */
interface Engine {
  w: number; h: number; dpr: number; k: number; tx: number; ty: number;
  sx: Float32Array; sy: Float32Array;
  base: HTMLCanvasElement | null; baseDirty: boolean;
  blob: { key: string; canvases: HTMLCanvasElement[] } | null;
  sprites: Map<string, HTMLCanvasElement>;
  grid: SpatialGrid | null; gridIds: number[];
  hover: number; raf: number;
  drag: { x: number; y: number; tx: number; ty: number; moved: boolean } | null;
  /** Select tool gesture in progress: a free-hand path (lasso) or two corners (box). */
  lasso: { tool: "lasso" | "box"; pts: Pt[]; shift: boolean } | null;
  /** Screen positions of the overlay markers (feed candidates) and of the ideas. */
  fx: Float32Array; fy: Float32Array; ix: Float32Array; iy: Float32Array;
}

function newEngine(): Engine {
  return { w: 0, h: 0, dpr: 1, k: 1, tx: 0, ty: 0, sx: new Float32Array(0), sy: new Float32Array(0),
    base: null, baseDirty: true, blob: null, sprites: new Map(), grid: null, gridIds: [], hover: -1, raf: 0, drag: null,
    lasso: null, fx: new Float32Array(0), fy: new Float32Array(0), ix: new Float32Array(0), iy: new Float32Array(0) };
}

/** Soft round brush (alpha only) that the project density is accumulated with. */
function brush(e: Engine, radius: number): HTMLCanvasElement {
  const key = `brush|${radius}`;
  let c = e.sprites.get(key);
  if (!c) {
    c = document.createElement("canvas");
    c.width = c.height = radius * 2;
    const g = c.getContext("2d");
    if (g) {
      const grad = g.createRadialGradient(radius, radius, 0, radius, radius, radius);
      grad.addColorStop(0, "rgba(0,0,0,0.16)");
      grad.addColorStop(0.45, "rgba(0,0,0,0.08)");
      grad.addColorStop(1, "rgba(0,0,0,0)");
      g.fillStyle = grad;
      g.fillRect(0, 0, radius * 2, radius * 2);
    }
    e.sprites.set(key, c);
  }
  return c;
}

/** Alpha of the project bubble at its densest. */
const PEAK = 0.26;

/** Density -> soft tinted cloud: alpha saturates smoothly instead of piling up to a solid patch. */
function tint(g: CanvasRenderingContext2D, w: number, h: number, color: string) {
  const img = g.getImageData(0, 0, w, h), d = img.data;
  const n = parseInt(color.slice(1), 16), r = (n >> 16) & 255, gr = (n >> 8) & 255, b = n & 255;
  for (let i = 0; i < d.length; i += 4) {
    const a = d[i + 3] / 255;
    d[i] = r; d[i + 1] = gr; d[i + 2] = b;
    d[i + 3] = Math.round(255 * Math.min(PEAK, PEAK * 1.3 * (a / (a + 0.35))));
  }
  g.putImageData(img, 0, 0);
}

const NO_PROJECTS: string[] = [];
const NO_FEED: FeedPoint[] = [];
const NO_IDEAS: MapOverlay["ideas"] = [];

export default function TopicMap({
  data, activeProjectId = null, interactive = true, onOpenPaper, className = "", insetTop, insetBottom, pad, fit = false,
  colorMode = "cluster", checkedProjects, dotSize = 1, dotOpacity = 1, showLabels = true, labelSize = 11,
  refsVisible, highlightIds = null, yearRange = null, zoomButtons = false, apiRef,
  overlay = null, selectTool = "off", selected = null, onSelect, addedFeed, onAddFeed,
}: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [eng] = useState(newEngine);
  const [showRefs, setShowRefs] = useState(true);
  const [zoomed, setZoomed] = useState(false);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [feedHover, setFeedHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const feedTimer = useRef<number | undefined>(undefined);
  const feedHoverRef = useRef(-1);
  const selecting = selectTool !== "off";

  // Library papers last so they sit on top of the faint references.
  const model = useMemo(() => {
    const pts = [...data.points.filter((p) => p.r), ...data.points.filter((p) => !p.r)];
    const mutedIds = new Set(colorMode === "cluster" ? data.clusters.filter((c) => c.muted).map((c) => c.id) : []);
    const colors = pointColors(pts, colorMode, data.clusters, data.projects, checkedProjects ?? NO_PROJECTS, yearRange);
    const groups = new Map<string, { color: string; muted: boolean; dim: boolean; ref: number[]; lib: number[] }>();
    pts.forEach((p, i) => {
      const muted = mutedIds.has(p.c);
      const dim = !!highlightIds && !highlightIds.has(p.id);
      const key = `${colors[i]}|${muted ? 1 : 0}|${dim ? 1 : 0}`;
      const g = groups.get(key) ?? { color: colors[i], muted, dim, ref: [], lib: [] };
      (p.r ? g.ref : g.lib).push(i);
      groups.set(key, g);
    });
    const hasRefs = pts.some((p) => p.r);
    let x0 = 1, x1 = 0, y0 = 1, y1 = 0;
    for (const p of pts) { if (p.x < x0) x0 = p.x; if (p.x > x1) x1 = p.x; if (p.y < y0) y0 = p.y; if (p.y > y1) y1 = p.y; }
    const box = x1 > x0 && y1 > y0 ? { x0, y0, bw: x1 - x0, bh: y1 - y0 } : { x0: 0, y0: 0, bw: 1, bh: 1 };
    return { pts, colors, groups: [...groups.values()], hasRefs, box };
  }, [data, colorMode, checkedProjects, highlightIds, yearRange]);

  const feed = overlay?.feed ?? NO_FEED;
  const ideas = overlay?.ideas ?? NO_IDEAS;
  const feedModel = useMemo(() => {
    const colors = feedColors(feed, model.pts, model.colors, colorMode);
    return { colors, groups: groupByColor(colors) };
  }, [feed, model, colorMode]);

  const activeKey = (checkedProjects ?? (activeProjectId ? [activeProjectId] : NO_PROJECTS)).join(",");
  const activeIdx = useMemo(
    () => activeKey.split(",").filter(Boolean).map((id) => data.projects.findIndex((p) => p.id === id)).filter((i) => i >= 0),
    [data.projects, activeKey]);
  const refsOn = (refsVisible ?? showRefs) && model.hasRefs;

  // Everything drawn is derived from `eng` + the props below; `draw` is the only writer of the canvas.
  const padX = pad ?? PAD_X, padY = pad ?? PAD_Y;
  const top = insetTop ?? padY, bottom = insetBottom ?? padY;
  const latest = useRef({ model, activeIdx, refsOn, data, insetTop: top, insetBottom: bottom, padX, fit, dotSize, dotOpacity, showLabels, labelSize,
    feed, feedModel, ideas, selected, selectTool, highlightIds });
  useEffect(() => {
    latest.current = { model, activeIdx, refsOn, data, insetTop: top, insetBottom: bottom, padX, fit, dotSize, dotOpacity, showLabels, labelSize,
      feed, feedModel, ideas, selected, selectTool, highlightIds };
  });

  /** Unit-square coordinates -> unzoomed card pixels (stretched, or aspect-preserving fit of the bounding box, centred). */
  const place = useCallback((x: number, y: number) => {
    const { insetTop: pt, insetBottom: pb, padX: px, fit: f, model: m } = latest.current;
    const aw = eng.w - 2 * px, ah = eng.h - pt - pb;
    if (!f) return { x: px + x * aw, y: pt + y * ah };
    const { x0, y0, bw, bh } = m.box;
    // The layout has no true aspect (axes are normalised): stretch to the card, but at most 2:1 so clusters keep their shape.
    let kx = aw / bw, ky = ah / bh;
    if (kx > 2 * ky) kx = 2 * ky; else if (ky > 2 * kx) ky = 2 * kx;
    return { x: px + (aw - bw * kx) / 2 + (x - x0) * kx, y: pt + (ah - bh * ky) / 2 + (y - y0) * ky };
  }, [eng]);

  /** Screen positions of the feed markers and ideas (they follow the view like the dots; cheap, so never cached). */
  const projectOverlay = useCallback(() => {
    const { feed: f, ideas: ids } = latest.current;
    if (eng.fx.length !== f.length) { eng.fx = new Float32Array(f.length); eng.fy = new Float32Array(f.length); }
    for (let i = 0; i < f.length; i++) {
      const q = place(f[i].x, f[i].y);
      eng.fx[i] = q.x * eng.k + eng.tx; eng.fy[i] = q.y * eng.k + eng.ty;
    }
    if (eng.ix.length !== ids.length) { eng.ix = new Float32Array(ids.length); eng.iy = new Float32Array(ids.length); }
    for (let i = 0; i < ids.length; i++) {
      const q = place(ids[i].x, ids[i].y);
      eng.ix[i] = q.x * eng.k + eng.tx; eng.iy[i] = q.y * eng.k + eng.ty;
    }
  }, [eng, place]);

  const project = useCallback(() => {
    const { pts } = latest.current.model;
    if (eng.sx.length !== pts.length) { eng.sx = new Float32Array(pts.length); eng.sy = new Float32Array(pts.length); }
    for (let i = 0; i < pts.length; i++) {
      const q = place(pts[i].x, pts[i].y);
      eng.sx[i] = q.x * eng.k + eng.tx;
      eng.sy[i] = q.y * eng.k + eng.ty;
    }
  }, [eng, place]);

  const dotR = useCallback(() => {
    const s = Math.min(2.2, Math.sqrt(eng.k)) * latest.current.dotSize;
    return { lib: 2.7 * s, ref: 1.15 * s };
  }, [eng]);

  /** The dots of every group onto `g` (logical px). `inView` limits work on the cached screen layer. */
  const paintDots = useCallback((g: CanvasRenderingContext2D, inView: (i: number) => boolean) => {
    const { model: m, refsOn: refs, dotOpacity: op } = latest.current;
    const r = dotR();
    const dimK = (grp: { dim: boolean }) => (grp.dim ? 0.12 : 1);
    if (refs) {
      for (const grp of m.groups) {
        const rr = grp.muted ? r.ref * 0.8 : r.ref;
        g.beginPath();
        for (const i of grp.ref) if (inView(i)) { g.moveTo(eng.sx[i] + rr, eng.sy[i]); g.arc(eng.sx[i], eng.sy[i], rr, 0, 6.2832); }
        g.fillStyle = rgba(grp.color, (grp.muted ? 0.18 : 0.3) * op * dimK(grp));
        g.fill();
      }
    }
    for (const grp of m.groups) {
      const rl = grp.muted ? r.lib * 0.7 : r.lib;
      g.beginPath();
      for (const i of grp.lib) if (inView(i)) { g.moveTo(eng.sx[i] + rl, eng.sy[i]); g.arc(eng.sx[i], eng.sy[i], rl, 0, 6.2832); }
      g.fillStyle = rgba(grp.color, (grp.muted ? 0.5 : 0.92) * op * dimK(grp));
      g.fill();
      g.lineWidth = 0.8;
      g.strokeStyle = `rgba(255,255,255,${(grp.muted ? 0.5 : 0.85) * dimK(grp)})`;
      g.stroke();
    }
  }, [eng, dotR]);

  const drawBase = useCallback(() => {
    if (!eng.base) eng.base = document.createElement("canvas");
    const c = eng.base;
    c.width = Math.max(1, Math.round(eng.w * eng.dpr)); c.height = Math.max(1, Math.round(eng.h * eng.dpr));
    const g = c.getContext("2d");
    if (!g) return;
    g.setTransform(eng.dpr, 0, 0, eng.dpr, 0, 0);
    paintDots(g, (i) => eng.sx[i] > -4 && eng.sx[i] < eng.w + 4 && eng.sy[i] > -4 && eng.sy[i] < eng.h + 4);
    eng.baseDirty = false;
  }, [eng, paintDots]);

  /** One soft bubble layer per checked project (cached until the view or the selection changes). */
  const blobsFor = useCallback((): HTMLCanvasElement[] => {
    const { model: m, activeIdx: act, data: d } = latest.current;
    if (!act.length) return [];
    const key = `${act.join(",")}|${eng.k}|${eng.tx}|${eng.ty}|${eng.w}|${eng.h}|${m.pts.length}`;
    if (eng.blob?.key === key) return eng.blob.canvases;
    const canvases = act.map((pi) => {
      const c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(eng.w / 2)); c.height = Math.max(1, Math.round(eng.h / 2));
      const g = c.getContext("2d");
      if (g) {
        // Kernel ~3 % of the shorter canvas side (more for sparse projects), in half-resolution pixels.
        const members = d.projects[pi].count || 0;
        const sparse = members < 25 ? 1.7 : members < 80 ? 1.35 : 1;
        const radius = Math.max(5, Math.round(0.03 * Math.min(eng.w, eng.h) * sparse * Math.min(2.5, Math.sqrt(eng.k)) / 2));
        const sp = brush(eng, radius);
        m.pts.forEach((p, i) => {
          if (!p.r && p.p.includes(pi)) g.drawImage(sp, eng.sx[i] / 2 - radius, eng.sy[i] / 2 - radius);
        });
        tint(g, c.width, c.height, d.projects[pi].color);
      }
      return c;
    });
    eng.blob = { key, canvases };
    return canvases;
  }, [eng]);

  /** The whole scene in logical px. `live` = the on-screen canvas (cached dot layer, hover ring); not live = export. */
  const paint = useCallback((g: CanvasRenderingContext2D, live: boolean) => {
    const { model: m, activeIdx: act, data: d, dotOpacity: op, showLabels: labelsOn, labelSize: ls,
      feed: fd, feedModel: fm, ideas: ide, selected: sel } = latest.current;
    if (eng.baseDirty) { project(); if (live) drawBase(); }
    if (!live) project();
    projectOverlay();
    for (const canvas of blobsFor()) {
      g.save();
      g.filter = "blur(3px)";
      g.drawImage(canvas, 0, 0, eng.w, eng.h);
      g.restore();
    }
    const fade = act.length ? 0.15 : sel && sel.size ? 0.4 : 1;
    if (live) {
      if (eng.base) { g.globalAlpha = fade; g.drawImage(eng.base, 0, 0, eng.w, eng.h); g.globalAlpha = 1; }
    } else {
      g.globalAlpha = fade;
      paintDots(g, (i) => eng.sx[i] > -4 && eng.sx[i] < eng.w + 4 && eng.sy[i] > -4 && eng.sy[i] < eng.h + 4);
      g.globalAlpha = 1;
    }
    const r = dotR();
    if (act.length) {
      for (let i = 0; i < m.pts.length; i++) {
        const p = m.pts[i];
        if (p.r || !act.some((pi) => p.p.includes(pi))) continue;
        if (highlightIds && !highlightIds.has(p.id)) continue;
        g.beginPath(); g.arc(eng.sx[i], eng.sy[i], r.lib + 0.8, 0, 6.2832);
        g.globalAlpha = op;
        g.fillStyle = m.colors[i]; g.fill();
        g.globalAlpha = 1;
        g.lineWidth = 1; g.strokeStyle = "#fff"; g.stroke();
      }
    }
    // Selected library papers: the dot again at full strength with a violet ring.
    if (sel && sel.size) {
      for (let i = 0; i < m.pts.length; i++) {
        const p = m.pts[i];
        if (p.r || !sel.has(p.id)) continue;
        const x = eng.sx[i], y = eng.sy[i];
        if (x < -6 || x > eng.w + 6 || y < -6 || y > eng.h + 6) continue;
        g.beginPath(); g.arc(x, y, r.lib + 2.6, 0, 6.2832);
        g.lineWidth = 1.7; g.strokeStyle = ACCENT; g.stroke();
        g.beginPath(); g.arc(x, y, r.lib + 0.6, 0, 6.2832);
        g.globalAlpha = op; g.fillStyle = m.colors[i]; g.fill(); g.globalAlpha = 1;
      }
    }
    // Feed candidates: hollow diamonds (a ring in the colour of the nearest library paper's dot).
    if (fd.length) {
      const dr = Math.max(3.4, r.lib * 1.35);
      for (const grp of fm.groups) {
        g.beginPath();
        for (const i of grp.idx) {
          const x = eng.fx[i], y = eng.fy[i];
          if (x > -8 && x < eng.w + 8 && y > -8 && y < eng.h + 8) diamondPath(g, x, y, dr);
        }
        g.fillStyle = rgba(grp.color, 0.16 * op); g.fill();
        g.lineWidth = 1.5; g.strokeStyle = rgba(grp.color, 0.95); g.stroke();
      }
      if (sel && sel.size) {
        g.beginPath();
        for (let i = 0; i < fd.length; i++) if (sel.has(fd[i].id)) diamondPath(g, eng.fx[i], eng.fy[i], dr + 2.6);
        g.lineWidth = 1.8; g.strokeStyle = ACCENT; g.stroke();
      }
      if (live && feedHoverRef.current >= 0 && feedHoverRef.current < fd.length) {
        const i = feedHoverRef.current;
        g.beginPath(); diamondPath(g, eng.fx[i], eng.fy[i], dr + 2);
        g.fillStyle = "rgba(255,255,255,0.95)"; g.fill(); g.lineWidth = 1.8; g.strokeStyle = fm.colors[i]; g.stroke();
      }
    }
    // Pasted ideas: lines to the nearest library papers, then the star.
    ide.forEach((idea, n) => {
      if (!idea.placed) return;
      const sx = eng.ix[n], sy = eng.iy[n];
      g.lineWidth = 1; g.strokeStyle = rgba(ACCENT, 0.5);
      g.beginPath();
      for (const nb of idea.neighbours) {
        const q = place(nb.x, nb.y);
        g.moveTo(sx, sy); g.lineTo(q.x * eng.k + eng.tx, q.y * eng.k + eng.ty);
      }
      g.stroke();
      g.lineWidth = 1.5; g.strokeStyle = ACCENT;
      for (const nb of idea.neighbours) {
        const q = place(nb.x, nb.y);
        g.beginPath(); g.arc(q.x * eng.k + eng.tx, q.y * eng.k + eng.ty, r.lib + 2.2, 0, 6.2832); g.stroke();
      }
      const R = 10;
      g.beginPath();
      starVertices(sx, sy, R).forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.closePath();
      g.fillStyle = ACCENT; g.fill(); g.lineJoin = "round"; g.lineWidth = 1.8; g.strokeStyle = "#fff"; g.stroke();
      g.font = "600 11px system-ui, 'Segoe UI', Roboto, sans-serif"; g.textAlign = "left"; g.textBaseline = "middle";
      g.lineWidth = 3.5; g.strokeStyle = "rgba(255,255,255,0.92)"; g.strokeText(idea.label, sx + R + 4, sy);
      g.fillStyle = ACCENT; g.fillText(idea.label, sx + R + 4, sy);
    });
    if (live && eng.hover >= 0) {
      const i = eng.hover;
      g.beginPath(); g.arc(eng.sx[i], eng.sy[i], (m.pts[i].r ? r.ref : r.lib) + 3.2, 0, 6.2832);
      g.fillStyle = "rgba(255,255,255,0.95)"; g.fill();
      g.lineWidth = 1.6; g.strokeStyle = m.colors[i]; g.stroke();
      g.beginPath(); g.arc(eng.sx[i], eng.sy[i], (m.pts[i].r ? r.ref : r.lib) + 0.6, 0, 6.2832);
      g.fillStyle = m.colors[i]; g.fill();
    }
    if (live && eng.lasso) {
      const poly = eng.lasso.tool === "box" && eng.lasso.pts.length >= 2
        ? rectPolygon(eng.lasso.pts[0], eng.lasso.pts[eng.lasso.pts.length - 1]) : eng.lasso.pts;
      if (poly.length > 1) {
        g.beginPath(); poly.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
        if (poly.length > 2) g.closePath();
        g.fillStyle = rgba(ACCENT, 0.08); g.fill();
        g.setLineDash([5, 4]); g.lineWidth = 1.5; g.strokeStyle = ACCENT; g.stroke(); g.setLineDash([]);
      }
    }
    if (!labelsOn) return;
    // Cluster labels: text with a white halo, biggest first, an overlapping one is skipped.
    const px = eng.w < 380 ? Math.max(8, ls - 1) : ls;
    const fontFor = (muted: boolean) => `${muted ? 400 : 600} ${px}px system-ui, 'Segoe UI', Roboto, sans-serif`;
    g.textAlign = "center"; g.textBaseline = "middle";
    const boxes: (LabelBox & { muted: boolean })[] = d.clusters.map((c) => {
      const text = c.label;
      g.font = fontFor(!!c.muted);
      const w = g.measureText(text).width + 8, h = px + 4;
      const q = place(c.x, c.y);
      const x = Math.min(eng.w - w / 2 - 2, Math.max(w / 2 + 2, q.x * eng.k + eng.tx));
      const y = Math.min(eng.h - h / 2 - 2, Math.max(h / 2 + 2, q.y * eng.k + eng.ty));
      return { text, x, y, w, h, weight: c.muted ? c.size * 0.01 : c.size, muted: !!c.muted };
    });
    g.lineJoin = "round"; g.lineWidth = 3.5;
    for (const l of placeLabels(boxes)) {
      g.font = fontFor(l.muted);
      g.strokeStyle = "rgba(255,255,255,0.92)"; g.strokeText(l.text, l.x, l.y);
      g.fillStyle = l.muted ? MUTED_INK : "#1f2937"; g.fillText(l.text, l.x, l.y);
    }
  }, [eng, project, projectOverlay, drawBase, paintDots, blobsFor, dotR, place, highlightIds]);

  const compose = useCallback(() => {
    const cv = canvasRef.current;
    const g = cv?.getContext("2d");
    if (!cv || !g || eng.w < 2) return;
    g.setTransform(eng.dpr, 0, 0, eng.dpr, 0, 0);
    g.clearRect(0, 0, eng.w, eng.h);
    paint(g, true);
  }, [eng, paint]);

  const schedule = useCallback(() => {
    if (eng.raf) return;
    eng.raf = requestAnimationFrame(() => { eng.raf = 0; compose(); });
  }, [eng, compose]);

  const invalidateBase = useCallback(() => {
    eng.baseDirty = true; eng.blob = null; eng.grid = null; schedule();
  }, [eng, schedule]);

  // Size + device pixel ratio.
  useEffect(() => {
    const wrap = wrapRef.current, cv = canvasRef.current;
    if (!wrap || !cv) return;
    const apply = () => {
      const w = wrap.clientWidth, h = wrap.clientHeight, dpr = window.devicePixelRatio || 1;
      if (w === eng.w && h === eng.h && dpr === eng.dpr) return;
      eng.w = w; eng.h = h; eng.dpr = dpr;
      cv.width = Math.max(1, Math.round(w * dpr)); cv.height = Math.max(1, Math.round(h * dpr));
      setSize({ w, h });
      invalidateBase();
    };
    apply();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(apply);
    ro?.observe(wrap);
    return () => { ro?.disconnect(); cancelAnimationFrame(eng.raf); eng.raf = 0; };
  }, [eng, invalidateBase]);

  // Data, references toggle or highlighted project changed.
  useEffect(() => { invalidateBase(); }, [model, refsOn, top, bottom, padX, fit, dotSize, dotOpacity, invalidateBase]);
  useEffect(() => { schedule(); }, [activeIdx, showLabels, labelSize, feed, feedModel, ideas, selected, schedule]);

  const gridFor = () => {
    if (eng.grid) return eng.grid;
    const { model: m, refsOn: refs } = latest.current;
    const ids: number[] = [];
    m.pts.forEach((p, i) => { if ((!p.r || refs) && eng.sx[i] >= 0 && eng.sx[i] <= eng.w && eng.sy[i] >= 0 && eng.sy[i] <= eng.h) ids.push(i); });
    eng.gridIds = ids;
    eng.grid = new SpatialGrid(ids.map((i) => eng.sx[i]), ids.map((i) => eng.sy[i]), CELL, ids.map((i) => (m.pts[i].r ? 0 : 4)));
    return eng.grid;
  };

  const hit = (x: number, y: number) => {
    const j = gridFor().nearest(x, y, HIT_RADIUS);
    return j < 0 ? -1 : eng.gridIds[j];
  };

  const local = (e: React.PointerEvent | React.MouseEvent) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };

  const setHoverIdx = (i: number, x: number, y: number) => {
    if (i !== eng.hover) { eng.hover = i; schedule(); }
    setHover((h) => (i < 0 ? (h ? null : h) : { i, x, y }));
  };

  const hitFeed = (x: number, y: number) => {
    const f = latest.current.feed;
    return f.length ? nearestMarker(eng.fx, eng.fy, x, y, HIT_RADIUS) : -1;
  };

  const cancelFeedHide = () => { window.clearTimeout(feedTimer.current); feedTimer.current = undefined; };
  /** Hides the feed card after a short grace, so the pointer can travel from the marker to the card's buttons. */
  const hideFeedSoon = () => {
    if (feedTimer.current !== undefined || feedHoverRef.current < 0) return;
    feedTimer.current = window.setTimeout(() => {
      feedTimer.current = undefined; feedHoverRef.current = -1; setFeedHover(null); schedule();
    }, 350);
  };
  const setFeedHoverIdx = (i: number, x = 0, y = 0) => {
    cancelFeedHide();
    if (i !== feedHoverRef.current) { feedHoverRef.current = i; schedule(); }
    setFeedHover({ i, x, y });
  };

  const onPointerMove = (e: React.PointerEvent) => {
    if (!interactive) return;
    const { x, y } = local(e);
    if (eng.lasso) {
      const l = eng.lasso;
      l.pts = l.tool === "box" ? [l.pts[0], [x, y]] : extendPath(l.pts, [x, y]);
      schedule();
      return;
    }
    if (selecting) return;
    if (eng.drag) {
      const dx = x - eng.drag.x, dy = y - eng.drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) eng.drag.moved = true;
      if (eng.drag.moved) { setView(eng.k, eng.drag.tx + dx, eng.drag.ty + dy); setHoverIdx(-1, 0, 0); }
      return;
    }
    if (e.pointerType === "touch") return;
    const f = hitFeed(x, y);
    if (f >= 0) { setHoverIdx(-1, 0, 0); setFeedHoverIdx(f, eng.fx[f], eng.fy[f]); return; }
    hideFeedSoon();
    setHoverIdx(hit(x, y), x, y);
  };

  const setView = (k: number, tx: number, ty: number) => {
    k = Math.min(MAX_ZOOM, Math.max(1, k));
    eng.k = k;
    eng.tx = Math.min(0, Math.max(eng.w - eng.w * k, tx));
    eng.ty = Math.min(0, Math.max(eng.h - eng.h * k, ty));
    setZoomed(k > 1.001);
    invalidateBase();
  };

  const onPointerDown = (e: React.PointerEvent) => {
    if (interactive && selecting && e.button === 0) {          // the select tool takes every pointer, touch included
      const { x, y } = local(e);
      eng.lasso = { tool: selectTool === "box" ? "box" : "lasso", pts: [[x, y]], shift: e.shiftKey };
      setHoverIdx(-1, 0, 0); cancelFeedHide(); feedHoverRef.current = -1; setFeedHover(null);
      canvasRef.current?.setPointerCapture?.(e.pointerId);
      schedule();
      return;
    }
    if (!interactive || e.button !== 0 || e.pointerType === "touch") return;
    const { x, y } = local(e);
    eng.drag = { x, y, tx: eng.tx, ty: eng.ty, moved: false };
    canvasRef.current?.setPointerCapture?.(e.pointerId);
  };

  /** Closes the lasso or box: the dots inside it (not references, not dimmed by the title highlight) and the feed markers inside. */
  const finishLasso = (e: React.PointerEvent) => {
    const l = eng.lasso;
    eng.lasso = null;
    schedule();
    if (!l) return;
    const { x, y } = local(e);
    const poly = l.tool === "box" ? rectPolygon(l.pts[0], l.pts[l.pts.length - 1]) : l.pts;
    const additive = l.shift || e.shiftKey;
    const cur = latest.current;
    if (isClickGesture(poly)) {                                  // a click: the one dot or marker under the pointer
      const fi = hitFeed(x, y);
      if (fi >= 0) { onSelect?.({ papers: [], feed: [cur.feed[fi].id], click: true }, additive); return; }
      const i = hit(x, y);
      if (i >= 0 && !cur.model.pts[i].r) { onSelect?.({ papers: [cur.model.pts[i].id], feed: [], click: true }, additive); return; }
      onSelect?.({ papers: [], feed: [], click: true }, additive);   // empty space: clears unless shift
      return;
    }
    const lib: number[] = [];
    cur.model.pts.forEach((p, i) => { if (!p.r && !(cur.highlightIds && !cur.highlightIds.has(p.id))) lib.push(i); });
    const papers = selectInPolygon(eng.sx, eng.sy, poly, lib).map((i) => cur.model.pts[i].id);
    const feedIds = selectInPolygon(eng.fx, eng.fy, poly).map((i) => cur.feed[i].id);
    onSelect?.({ papers, feed: feedIds, click: false }, additive);
  };

  const onPointerUp = (e: React.PointerEvent) => {
    if (eng.lasso) { finishLasso(e); return; }
    window.setTimeout(() => { eng.drag = null; }, 0);
  };
  const onPointerCancel = () => { eng.lasso = null; schedule(); window.setTimeout(() => { eng.drag = null; }, 0); };

  const onClick = (e: React.MouseEvent) => {
    if (!interactive || eng.drag?.moved || selecting) return;
    const { x, y } = local(e);
    const touch = (e.nativeEvent as PointerEvent).pointerType === "touch";
    const fi = hitFeed(x, y);
    if (fi >= 0) {                                               // a feed candidate: click opens its page, a first tap shows the card
      if (touch && feedHoverRef.current !== fi) { setFeedHoverIdx(fi, eng.fx[fi], eng.fy[fi]); return; }
      const url = latest.current.feed[fi].u;
      if (/^https?:\/\//i.test(url)) window.open(url, "_blank", "noopener,noreferrer");
      return;
    }
    const i = !touch && eng.hover >= 0 ? eng.hover : hit(x, y);   // the dot under the pointer is the one the tooltip shows
    if (i < 0) return;
    if (touch && eng.hover !== i) { setHoverIdx(i, x, y); return; }   // first tap shows the tooltip
    onOpenPaper?.(latest.current.model.pts[i].id);
  };

  // Ctrl/Cmd + wheel (and trackpad pinch) zooms around the cursor; plain wheel keeps scrolling the page.
  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv || !interactive) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const rect = cv.getBoundingClientRect();
      const cx = e.clientX - rect.left, cy = e.clientY - rect.top;
      const k2 = Math.min(MAX_ZOOM, Math.max(1, eng.k * Math.exp(-e.deltaY * 0.01)));
      const bx = (cx - eng.tx) / eng.k, by = (cy - eng.ty) / eng.k;
      eng.k = k2;
      eng.tx = Math.min(0, Math.max(eng.w - eng.w * k2, cx - bx * k2));
      eng.ty = Math.min(0, Math.max(eng.h - eng.h * k2, cy - by * k2));
      setZoomed(k2 > 1.001);
      eng.hover = -1;
      invalidateBase();
    };
    cv.addEventListener("wheel", onWheel, { passive: false });
    return () => cv.removeEventListener("wheel", onWheel);
  }, [eng, interactive, invalidateBase]);

  // Esc stops a lasso that is being drawn (the page clears the selection itself); the card timer is cleared on unmount.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && eng.lasso) { eng.lasso = null; schedule(); } };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); window.clearTimeout(feedTimer.current); };
  }, [eng, schedule]);

  const reset = () => { setView(1, 0, 0); };

  /** Zoom about the centre of the card (the +/- buttons). */
  const zoomBy = (f: number) => {
    const k2 = Math.min(MAX_ZOOM, Math.max(1, eng.k * f));
    const bx = (eng.w / 2 - eng.tx) / eng.k, by = (eng.h / 2 - eng.ty) / eng.k;
    eng.hover = -1;
    setView(k2, eng.w / 2 - bx * k2, eng.h / 2 - by * k2);
  };

  useEffect(() => {
    if (!apiRef) return;
    apiRef.current = {
      zoomBy, resetZoom: reset, size: () => ({ w: eng.w, h: eng.h }),
      paintView: (g) => paint(g, false),
    };
    return () => { apiRef.current = null; };
  });

  const pt = hover ? model.pts[hover.i] : null;
  const cluster = pt ? data.clusters.find((c) => c.id === pt.c) : null;
  const projNames = pt ? pt.p.map((i) => data.projects[i]?.name).filter(Boolean) : [];
  const flipLeft = hover ? hover.x > size.w * 0.55 : false;

  return (
    <div ref={wrapRef} className={`select-none ${className || "relative h-full w-full"}`}
      onPointerLeave={() => { if (!eng.drag) { setHoverIdx(-1, 0, 0); hideFeedSoon(); } }}>
      <canvas
        ref={canvasRef}
        role="img"
        aria-label="Map of all papers by topic"
        className="absolute inset-0 w-full h-full"
        style={{ touchAction: selecting ? "none" : "pan-y",
                 cursor: selecting ? "crosshair" : hover || feedHover ? "pointer" : zoomed ? "grab" : "default" }}
        onPointerMove={onPointerMove} onPointerDown={onPointerDown} onPointerUp={onPointerUp} onPointerCancel={onPointerCancel}
        onClick={onClick}
      />
      {interactive && (model.hasRefs || zoomed || zoomButtons) && (
        <div className="absolute right-2 top-2 flex items-center gap-1.5">
          {zoomButtons && (
            <div className="flex items-center rounded-full bg-raised/90 border border-line overflow-hidden">
              <button type="button" onClick={() => zoomBy(1.5)} aria-label="Zoom in" title="Zoom in"
                className="h-6 w-7 text-sm leading-none text-ink-2 hover:bg-accent-lo hover:text-accent">+</button>
              <button type="button" onClick={() => zoomBy(1 / 1.5)} aria-label="Zoom out" title="Zoom out"
                className="h-6 w-7 border-l border-line text-sm leading-none text-ink-2 hover:bg-accent-lo hover:text-accent">&minus;</button>
            </div>
          )}
          {zoomed && (
            <button type="button" onClick={reset}
              className="h-6 px-2 rounded-full bg-raised/90 border border-line text-[11px] text-ink-2 hover:border-accent-border hover:text-accent">
              Reset zoom
            </button>
          )}
          {model.hasRefs && refsVisible === undefined && (
            <button type="button" aria-pressed={refsOn} onClick={() => setShowRefs((v) => !v)}
              title="Cited papers without a PDF in your library (faint dots)"
              className={`h-6 px-2 rounded-full border text-[11px] ${refsOn ? "bg-accent-lo border-accent-border text-accent" : "bg-raised/90 border-line text-ink-3 hover:text-ink-2"}`}>
              references
            </button>
          )}
        </div>
      )}
      {interactive && pt && hover && (
        <div
          className="pointer-events-none absolute z-10 w-max max-w-[230px] rounded-lg bg-raised border border-line shadow-lg px-2.5 py-1.5"
          style={{ top: Math.max(4, Math.min(size.h - 70, hover.y + 14)),
                   ...(flipLeft ? { right: size.w - hover.x + 12 } : { left: hover.x + 12 }) }}
        >
          <p className="text-xs font-medium text-ink line-clamp-3">{pt.t}</p>
          <p className="mt-0.5 flex items-center gap-1.5 text-[11px] text-ink-2">
            <span className="inline-block w-2 h-2 rounded-full shrink-0 mt-px" style={{ background: model.colors[hover.i] }} />
            <span>{pt.topic ?? cluster?.label ?? "No topic"}{pt.r ? " · reference" : ""}{pt.yr ? ` · ${pt.yr}` : ""}</span>
          </p>
          {projNames.length > 0 && <p className="text-[11px] text-ink-3">in {projNames.join(", ")}</p>}
        </div>
      )}
      {interactive && !selecting && feedHover && feed[feedHover.i] && (
        <FeedCard point={feed[feedHover.i]} added={!!addedFeed?.has(feed[feedHover.i].id)} onAdd={onAddFeed}
          onPointerEnter={cancelFeedHide} onPointerLeave={hideFeedSoon}
          style={{ top: Math.max(4, Math.min(size.h - 150, feedHover.y - 6)),
                   ...(feedHover.x > size.w * 0.55 ? { right: size.w - feedHover.x + 8 } : { left: feedHover.x + 8 }) }} />
      )}
    </div>
  );
}
