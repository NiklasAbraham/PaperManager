import { describe, expect, it } from "vitest";
import { citationSourceLine, citationsPerYear } from "./citations";

describe("citationsPerYear", () => {
  const now = new Date("2026-11-29T12:00:00Z");
  it("divides by the age in years", () => {
    expect(citationsPerYear(1000, 2016, now)).toBe(100);
    expect(citationsPerYear(10, 2023, now)).toBe(3.3);
  });
  it("counts a paper of this or last year as one year old", () => {
    expect(citationsPerYear(40, 2026, now)).toBe(40);
    expect(citationsPerYear(40, 2025, now)).toBe(40);
  });
  it("is null without a count or a year", () => {
    expect(citationsPerYear(undefined, 2020, now)).toBeNull();
    expect(citationsPerYear(5, undefined, now)).toBeNull();
  });
});

describe("citationSourceLine", () => {
  it("names the service and the day", () => {
    expect(citationSourceLine("openalex", "2026-11-29T14:00:00+00:00")).toBe("OpenAlex, 29 Nov 2026");
    expect(citationSourceLine("semanticscholar", null)).toBe("Semantic Scholar");
  });
  it("is empty when nothing is known", () => {
    expect(citationSourceLine(undefined, "not a date")).toBe("");
  });
});
