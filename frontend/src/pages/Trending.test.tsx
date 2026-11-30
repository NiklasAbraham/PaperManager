import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as feed from "../api/feed";
import type { TrendingItem, TrendingList } from "../api/feed";
import * as client from "../api/client";
import Trending from "./Trending";

vi.mock("../api/feed");
vi.mock("../api/client", () => ({ listProjects: vi.fn() }));

const item = (rank: number): TrendingItem => ({
  id: `arxiv:2611.0000${rank}`, source: "arxiv", title: `Trending paper ${rank}`, authors: ["Ada Example"],
  abstract: "Synthetic abstract.", published: "2026-11-20T10:00:00Z", url: "https://example.invalid/abs/1",
  doi: null, categories: ["cs.LG"], score: 0.5, in_library: false, library_paper_id: null, my_label: null,
  neighbours: [{ paper_id: "p1", title: "Library paper on agents", similarity: 0.7 }],
  rank, votes: 10 + rank, visits: 100,
});

const list = (items: TrendingItem[], pulled_at: string | null = "2026-11-29T10:00:00+00:00"): TrendingList => ({
  interval: "7 Days", pulled_at, total: items.length, mode: "similarity", items,
});

describe("Trending", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(feed.getFeedStatus).mockResolvedValue({ enabled: true });
    vi.mocked(client.listProjects).mockResolvedValue([]);
    vi.mocked(feed.getTrending).mockResolvedValue(list([], null));
  });

  it("pulls the list with one button and shows rank and closest library papers", async () => {
    vi.mocked(feed.pullTrending).mockResolvedValue(list([item(1), item(2)]));
    render(<MemoryRouter><Trending /></MemoryRouter>);
    expect(await screen.findByText("Not pulled yet")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Pull trending from alphaXiv" }));
    expect(feed.pullTrending).toHaveBeenCalledWith("7 Days");
    expect(await screen.findByText("Trending paper 1")).toBeInTheDocument();
    expect(screen.getByText("#2")).toBeInTheDocument();
    expect(screen.getAllByText("Library paper on agents")).toHaveLength(2);
  });

  it("opens a paper already in the library there, not on arXiv", async () => {
    const mine = { ...item(1), in_library: true, library_paper_id: "lib-7" };
    vi.mocked(feed.getTrending).mockResolvedValue(list([mine, item(2)]));
    render(<MemoryRouter><Trending /></MemoryRouter>);
    expect((await screen.findByRole("link", { name: "Trending paper 1" })).getAttribute("href")).toBe("/paper/lib-7");
    expect(screen.getByRole("link", { name: "Trending paper 2" }).getAttribute("href")).toBe("https://example.invalid/abs/1");
  });

  it("says so when the feed is off", async () => {
    vi.mocked(feed.getFeedStatus).mockResolvedValue({ enabled: false });
    render(<MemoryRouter><Trending /></MemoryRouter>);
    expect(await screen.findByText("The paper feed is switched off")).toBeInTheDocument();
  });
});
