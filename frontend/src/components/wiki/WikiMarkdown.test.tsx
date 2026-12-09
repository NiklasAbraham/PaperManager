import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import WikiMarkdown from "./WikiMarkdown";
import { wikiLinksToMarkdown } from "./wikiLinks";

describe("wikiLinksToMarkdown", () => {
  it("turns wikilinks into page links and marks unknown pages", () => {
    const md = wikiLinksToMarkdown("See [[score-matching|Score matching]], [[overview]] and [[ddim]].", "p1",
      new Set(["score-matching", "overview"]));
    expect(md).toBe(
      "See [Score matching](/projects/p1/wiki/score-matching), [overview](/projects/p1/wiki/overview) " +
      'and [ddim](/projects/p1/wiki/ddim "wiki-missing").',
    );
  });
});

describe("WikiMarkdown", () => {
  it("renders wikilinks and paper citations as router links", () => {
    render(
      <MemoryRouter>
        <WikiMarkdown projectId="p1" known={new Set(["overview"])}
          markdown={"Noise [Ho et al. 2020](/paper/abc). Back to [[overview|the overview]]; see [[ddim]]."} />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Ho et al. 2020" })).toHaveAttribute("href", "/paper/abc");
    expect(screen.getByRole("link", { name: "the overview" })).toHaveAttribute("href", "/projects/p1/wiki/overview");
    expect(screen.getByRole("link", { name: "ddim" })).toHaveAttribute("title", "This page has not been written yet");
  });
});
