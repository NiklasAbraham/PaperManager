import { describe, expect, it } from "vitest";
import { clickSelection, extendPath, isClickGesture, mergeSelection, pointInPolygon, polygonBounds, rectPolygon, selectInPolygon, type Pt } from "./lasso";

const square: Pt[] = [[0, 0], [10, 0], [10, 10], [0, 10]];
// a "C" shape: the notch (x 4..10, y 4..6) is outside
const cShape: Pt[] = [[0, 0], [10, 0], [10, 4], [4, 4], [4, 6], [10, 6], [10, 10], [0, 10]];

describe("pointInPolygon", () => {
  it("inside and outside a square", () => {
    expect(pointInPolygon(5, 5, square)).toBe(true);
    expect(pointInPolygon(11, 5, square)).toBe(false);
    expect(pointInPolygon(-0.1, 5, square)).toBe(false);
    expect(pointInPolygon(5, 10.5, square)).toBe(false);
  });
  it("handles a concave polygon", () => {
    expect(pointInPolygon(2, 5, cShape)).toBe(true);        // the spine
    expect(pointInPolygon(8, 5, cShape)).toBe(false);       // the notch
    expect(pointInPolygon(8, 2, cShape)).toBe(true);        // upper arm
    expect(pointInPolygon(8, 8, cShape)).toBe(true);        // lower arm
  });
  it("is independent of winding direction and of the start vertex", () => {
    const rev = [...square].reverse();
    const rot = [...square.slice(2), ...square.slice(0, 2)];
    for (const poly of [rev, rot]) {
      expect(pointInPolygon(3, 7, poly)).toBe(true);
      expect(pointInPolygon(30, 7, poly)).toBe(false);
    }
  });
  it("a path with fewer than three points contains nothing", () => {
    expect(pointInPolygon(0, 0, [])).toBe(false);
    expect(pointInPolygon(1, 1, [[0, 0], [2, 2]])).toBe(false);
  });
  it("a self-intersecting free-hand loop uses even-odd", () => {
    const bow: Pt[] = [[0, 0], [10, 10], [10, 0], [0, 10]];   // a bow tie: left and right triangles are inside, top and bottom are not
    expect(pointInPolygon(1, 5, bow)).toBe(true);
    expect(pointInPolygon(9, 5, bow)).toBe(true);
    expect(pointInPolygon(5, 1, bow)).toBe(false);
  });
});

describe("rectangles and paths", () => {
  it("builds a rectangle from any two opposite corners", () => {
    expect(rectPolygon([10, 20], [30, 5])).toEqual([[10, 5], [30, 5], [30, 20], [10, 20]]);
    expect(pointInPolygon(20, 10, rectPolygon([30, 20], [10, 5]))).toBe(true);
  });
  it("bounds", () => {
    expect(polygonBounds(cShape)).toEqual({ x0: 0, y0: 0, x1: 10, y1: 10 });
    expect(polygonBounds([])).toBeNull();
  });
  it("extendPath drops points that are too close to the last one", () => {
    let path: Pt[] = [[0, 0]];
    path = extendPath(path, [1, 1]);
    expect(path).toHaveLength(1);
    path = extendPath(path, [5, 0]);
    expect(path).toHaveLength(2);
    expect(extendPath(path, [5.5, 0.5], 0.5)).toHaveLength(3);
  });
  it("a tiny gesture is a click", () => {
    expect(isClickGesture([[5, 5]])).toBe(true);
    expect(isClickGesture([[5, 5], [6, 6], [4, 5]])).toBe(true);
    expect(isClickGesture(rectPolygon([0, 0], [30, 30]))).toBe(false);
    expect(isClickGesture([])).toBe(true);
  });
});

describe("selectInPolygon", () => {
  const xs = [1, 5, 9, 20, 5, 8], ys = [1, 5, 9, 20, 5, 5];
  it("returns the indices inside, in order", () => {
    expect(selectInPolygon(xs, ys, square)).toEqual([0, 1, 2, 4, 5]);
  });
  it("only looks at the candidate indices when given", () => {
    expect(selectInPolygon(xs, ys, square, [1, 3, 4])).toEqual([1, 4]);
  });
  it("respects the concave notch", () => {
    expect(selectInPolygon(xs, ys, cShape)).toEqual([0, 2]);   // (5, 5), (5, 5) and (8, 5) are in the notch
  });
  it("an open or tiny path selects nothing", () => {
    expect(selectInPolygon(xs, ys, [[0, 0], [10, 10]])).toEqual([]);
    expect(selectInPolygon(xs, ys, [])).toEqual([]);
  });
  it("works on typed arrays like the engine's screen positions", () => {
    expect(selectInPolygon(new Float32Array(xs), new Float32Array(ys), square)).toEqual([0, 1, 2, 4, 5]);
  });
});

describe("selection merging", () => {
  it("a lasso replaces the selection, with shift it adds", () => {
    const cur = new Set(["a", "b"]);
    expect([...mergeSelection(cur, ["c"], false)]).toEqual(["c"]);
    expect([...mergeSelection(cur, ["b", "c"], true)].sort()).toEqual(["a", "b", "c"]);
    expect(cur.size).toBe(2);                                           // never mutates the current set
    expect(mergeSelection(cur, [], false).size).toBe(0);
  });
  it("a click picks one dot; with shift it toggles", () => {
    const cur = new Set(["a", "b"]);
    expect([...clickSelection(cur, "c", false)]).toEqual(["c"]);
    expect([...clickSelection(cur, "c", true)].sort()).toEqual(["a", "b", "c"]);
    expect([...clickSelection(cur, "a", true)]).toEqual(["b"]);
  });
});
