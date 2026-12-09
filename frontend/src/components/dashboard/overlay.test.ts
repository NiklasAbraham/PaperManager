import { describe, expect, it } from "vitest";
import type { FeedPoint, QueryPlacement } from "./explorerApi";
import { ACCENT, diamondPath, feedColors, feedCountText, feedMeta, groupByColor, ideaFromPlacement, nearestMarker, nextIdeaLabel, starVertices } from "./overlay";

const fp = (id: string, nn: string | null, o: Partial<FeedPoint> = {}): FeedPoint =>
  ({ id, x: 0.5, y: 0.5, t: `Candidate ${id}`, a: ["Ada Example"], d: "2026-11-19", s: "arxiv", u: "https://example.invalid/x", lib: null, sc: null, nn, ...o });

describe("feed marker colours", () => {
  const pts = [{ id: "p1" }, { id: "p2" }, { id: "p3" }];
  const colors = ["#2a78d6", "#eb6834", "#9ca3af"];
  const feed = [fp("f1", "p1"), fp("f2", "p2"), fp("f3", "p3"), fp("f4", null), fp("f5", "gone")];
  it("carry the nearest library paper's colour in cluster and project mode", () => {
    for (const mode of ["cluster", "project"] as const) {
      expect(feedColors(feed, pts, colors, mode)).toEqual(["#2a78d6", "#eb6834", ACCENT, ACCENT, ACCENT]);   // neutral or unknown -> accent
    }
  });
  it("use one colour where the mode describes library papers only", () => {
    for (const mode of ["year", "status", "none"] as const) {
      expect(new Set(feedColors(feed, pts, colors, mode))).toEqual(new Set([ACCENT]));
    }
  });
  it("group by colour", () => {
    expect(groupByColor(["a", "b", "a", "c", "a"])).toEqual([{ color: "a", idx: [0, 2, 4] }, { color: "b", idx: [1] }, { color: "c", idx: [3] }]);
    expect(groupByColor([])).toEqual([]);
  });
});

describe("ideas", () => {
  const placement = (o: Partial<QueryPlacement> = {}): QueryPlacement => ({
    state: "ready", placed: true, x: 0.3, y: 0.7, mode: "document",
    neighbours: [{ id: "p1", score: 0.9, x: 0.3, y: 0.7, title: "T", year: 2024, status: "read" }], ...o });
  it("keeps the position and a short single-line preview, not the text", () => {
    const text = "A title\n\n" + "word ".repeat(200);
    const idea = ideaFromPlacement(placement(), "k1", "Idea 1", text);
    expect(idea).toMatchObject({ key: "k1", label: "Idea 1", placed: true, x: 0.3, y: 0.7, mode: "document" });
    expect(idea.preview.length).toBeLessThanOrEqual(80);
    expect(idea.preview).not.toContain("\n");
    expect(JSON.stringify(idea)).not.toContain("word ".repeat(30));
  });
  it("an unplaced idea keeps its neighbours and is flagged", () => {
    const idea = ideaFromPlacement(placement({ placed: false, x: undefined, y: undefined }), "k", "Idea 2", "Some text of an idea that is long enough");
    expect(idea.placed).toBe(false);
    expect(idea.neighbours).toHaveLength(1);
  });
  it("labels reuse the lowest free number", () => {
    expect(nextIdeaLabel([])).toBe("Idea 1");
    expect(nextIdeaLabel([{ label: "Idea 1" }, { label: "Idea 3" }])).toBe("Idea 2");
    expect(nextIdeaLabel([{ label: "Idea 1" }, { label: "Idea 2" }])).toBe("Idea 3");
  });
});

describe("shapes and hit-testing", () => {
  it("a diamond is four vertices, closed", () => {
    const calls: string[] = [];
    diamondPath({ moveTo: () => calls.push("m"), lineTo: () => calls.push("l"), closePath: () => calls.push("c") }, 10, 10, 4);
    expect(calls).toEqual(["m", "l", "l", "l", "c"]);
  });
  it("a star has ten alternating vertices, one pointing up", () => {
    const v = starVertices(50, 50, 10);
    expect(v).toHaveLength(10);
    expect(v[0][0]).toBeCloseTo(50); expect(v[0][1]).toBeCloseTo(40);
    expect(Math.hypot(v[1][0] - 50, v[1][1] - 50)).toBeCloseTo(4.5);
  });
  it("finds the nearest marker within the radius", () => {
    const xs = [10, 50, 52], ys = [10, 50, 50];
    expect(nearestMarker(xs, ys, 51, 50, 8)).toBe(1);       // ties go to the first of equal distance
    expect(nearestMarker(xs, ys, 100, 100, 8)).toBe(-1);
    expect(nearestMarker(xs, ys, 51, 50, 8, (i) => i !== 1)).toBe(2);
  });
});

describe("texts", () => {
  it("counts placed, not placed and truncated candidates", () => {
    expect(feedCountText({ placed: 12, not_placed: 0, truncated: 0 })).toBe("12 placed");
    expect(feedCountText({ placed: 12, not_placed: 3, truncated: 0 })).toBe("12 placed · 3 candidates not placed");
    expect(feedCountText({ placed: 1, not_placed: 1, truncated: 40 })).toBe("1 placed · 1 candidate not placed · 40 older not shown");
  });
  it("card meta line", () => {
    expect(feedMeta(fp("x", null))).toBe("Ada Example · 2026-11-19 · arxiv");
    expect(feedMeta({ a: [], d: "", s: "biorxiv" })).toBe("biorxiv");
  });
});
