import { describe, expect, it } from "vitest";
import { DEFAULTS, parseSettings, settingsToParams } from "./mapSettings";
import { EXPLORER_DEFAULTS, explorerToParams, isDefaultExplorer, mergeParams, parseExplorer } from "./explorerSettings";

const q = (s: string) => new URLSearchParams(s);

describe("explorer URL settings", () => {
  it("an old link (map settings only) means explorer defaults and its map settings are untouched", () => {
    const old = "color=year&refs=0&size=1.5&k=9&proj=a,b&y0=2018&y1=2024&q=diffusion";
    expect(parseExplorer(q(old))).toEqual(EXPLORER_DEFAULTS);
    const map = parseSettings(q(old));
    expect(mergeParams(settingsToParams(map), explorerToParams(parseExplorer(q(old)))).toString()).toBe(settingsToParams(map).toString());
    expect(parseSettings(q(old))).toEqual(parseSettings(q(`${old}&feed=1&fd=3&fs=0.5`)));     // new keys never disturb the old ones
  });

  it("the default view still has a clean URL", () => {
    expect(explorerToParams(EXPLORER_DEFAULTS).toString()).toBe("");
    expect(mergeParams(settingsToParams(DEFAULTS), explorerToParams(EXPLORER_DEFAULTS)).toString()).toBe("");
    expect(isDefaultExplorer(EXPLORER_DEFAULTS)).toBe(true);
  });

  it("round-trips the feed layer", () => {
    const e = { feed: true, feedDays: 14, feedMin: 0.35 };
    expect(explorerToParams(e).toString()).toBe("feed=1&fd=14&fs=0.35");
    expect(parseExplorer(explorerToParams(e))).toEqual(e);
    expect(explorerToParams({ ...EXPLORER_DEFAULTS, feed: true }).toString()).toBe("feed=1");
  });

  it("clamps and ignores garbage", () => {
    expect(parseExplorer(q("feed=yes&fd=99&fs=7"))).toEqual({ feed: false, feedDays: 30, feedMin: 1 });
    expect(parseExplorer(q("feed=1&fd=0&fs=-2"))).toEqual({ feed: true, feedDays: 1, feedMin: 0 });
    expect(parseExplorer(q("fd=abc&fs="))).toEqual(EXPLORER_DEFAULTS);
  });

  it("map and explorer keys live side by side", () => {
    const merged = mergeParams(settingsToParams({ ...DEFAULTS, color: "status" }), explorerToParams({ ...EXPLORER_DEFAULTS, feed: true }));
    expect(Object.fromEntries(merged)).toEqual({ color: "status", feed: "1" });
  });

  it("ideas and the selection have no URL keys at all", () => {
    const keys = new Set([...explorerToParams({ feed: true, feedDays: 2, feedMin: 0.2 }).keys(), ...settingsToParams({ ...DEFAULTS, q: "x", clusters: 5 }).keys()]);
    for (const k of keys) expect(["feed", "fd", "fs", "q", "k"]).toContain(k);
  });
});
