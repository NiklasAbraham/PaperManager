import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SelectionPanel from "./SelectionPanel";
import * as api from "./explorerApi";
import type { FeedPoint } from "./explorerApi";
import { chatAttachments, composition, nearestToCentre, selectedPapers, titlesText, type SelPaper } from "./selection";
import type { MapPoint } from "./api";

vi.mock("./explorerApi", async (orig) => ({
  ...(await orig<typeof import("./explorerApi")>()),
  listProjectsLite: vi.fn(), createProjectNamed: vi.fn(), addPapersToProject: vi.fn(), tagPapers: vi.fn(), fetchBibtex: vi.fn(),
}));

const clusters = [
  { id: 0, label: "Alpha topics", color: "#2a78d6" },
  { id: 1, label: "Beta topics", color: "#eb6834" },
  { id: 2, label: "Unparsed references", color: "#b4b2a9", muted: true },
];
const papers = (n: number): SelPaper[] =>
  Array.from({ length: n }, (_, i) => ({ id: `p${i}`, title: `Synthetic paper ${i}`, year: 2020 + (i % 5), status: (["unread", "reading", "read"] as const)[i % 3], cluster: i % 2, x: i / n, y: 0.5 }));
const feedPoint = (id: string, lib: string | null = null): FeedPoint =>
  ({ id, x: 0.1, y: 0.1, t: `Candidate ${id}`, a: ["Ada Example"], d: "2026-11-19", s: "arxiv", u: "https://example.invalid/" + id, lib, sc: null, nn: null });

function setup(n: number, extra: Partial<Parameters<typeof SelectionPanel>[0]> = {}) {
  const onAskChat = vi.fn(), onClear = vi.fn(), onOpenPaper = vi.fn();
  render(<SelectionPanel papers={papers(n)} feed={[]} clusters={clusters} onAskChat={onAskChat} onClear={onClear} onOpenPaper={onOpenPaper} {...extra} />);
  return { onAskChat, onClear, onOpenPaper };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.listProjectsLite).mockResolvedValue([{ id: "pr1", name: "Thesis" }, { id: "pr2", name: "Reading list" }]);
  vi.mocked(api.createProjectNamed).mockResolvedValue({ id: "pr9", name: "Fresh" });
  vi.mocked(api.addPapersToProject).mockResolvedValue(0);
  vi.mocked(api.tagPapers).mockResolvedValue(0);
  vi.mocked(api.fetchBibtex).mockResolvedValue("@article{p0,\n}\n");
  Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn().mockResolvedValue(undefined) }, configurable: true });
  URL.createObjectURL = vi.fn(() => "blob:x"); URL.revokeObjectURL = vi.fn();
});

describe("what the panel shows", () => {
  it("counts the selection, lists the papers and shows the clusters", () => {
    setup(6);
    expect(screen.getByRole("heading", { name: "6 papers selected" })).toBeInTheDocument();
    const mix = screen.getByRole("region", { name: "Clusters in the selection" });
    expect(within(mix).getByText("Alpha topics")).toBeInTheDocument();
    expect(within(mix).getAllByText("3")).toHaveLength(2);
    const list = screen.getByRole("region", { name: "Papers" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(6);
    expect(within(list).getByText("2020 · unread")).toBeInTheDocument();
  });

  it("caps the list at 200 and shows more on request", async () => {
    setup(450);
    const list = screen.getByRole("region", { name: "Papers" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(200);
    await userEvent.click(screen.getByRole("button", { name: /Show more \(250 papers left\)/ }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(400);
    await userEvent.click(screen.getByRole("button", { name: /Show more \(50 papers left\)/ }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(450);
    expect(screen.queryByRole("button", { name: /Show more/ })).toBeNull();
  });

  it("clicking a title opens the paper; Clear clears", async () => {
    const { onOpenPaper, onClear } = setup(3);
    await userEvent.click(screen.getByRole("button", { name: "Synthetic paper 1" }));
    expect(onOpenPaper).toHaveBeenCalledWith("p1");
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(onClear).toHaveBeenCalled();
  });

  it("lists feed candidates separately, with their own add button", async () => {
    const onAddFeed = vi.fn().mockResolvedValue(undefined);
    setup(2, { feed: [feedPoint("f1"), feedPoint("f2", "p-own")], onAddFeed });
    const feed = screen.getByRole("region", { name: "Feed candidates in the selection" });
    expect(screen.getByText("and 2 feed candidates")).toBeInTheDocument();
    expect(within(feed).getByText("in your library")).toBeInTheDocument();
    await userEvent.click(within(feed).getByRole("button", { name: "Add to library" }));
    expect(onAddFeed).toHaveBeenCalledWith(expect.objectContaining({ id: "f1" }));
    expect(within(screen.getByRole("region", { name: "Papers" })).getAllByRole("listitem")).toHaveLength(2);   // candidates are not in the paper list
  });
});

describe("actions", () => {
  it("adds every selected paper to the chosen project", async () => {
    setup(4);
    await userEvent.selectOptions(await screen.findByLabelText("Add to project"), "pr1");
    await userEvent.click(screen.getByRole("button", { name: "Add 4 papers" }));
    await waitFor(() => expect(api.addPapersToProject).toHaveBeenCalledTimes(1));
    expect(api.addPapersToProject).toHaveBeenCalledWith("pr1", ["p0", "p1", "p2", "p3"], expect.any(Function));
    expect(await screen.findByText("Added 4 papers to Thesis.")).toBeInTheDocument();
  });

  it("creates a project first when asked to", async () => {
    setup(2);
    await userEvent.selectOptions(await screen.findByLabelText("Add to project"), "__new");
    const add = screen.getByRole("button", { name: "Add 2 papers" });
    expect(add).toBeDisabled();
    await userEvent.type(screen.getByLabelText("New project name"), "Fresh");
    await userEvent.click(add);
    await waitFor(() => expect(api.addPapersToProject).toHaveBeenCalledWith("pr9", ["p0", "p1"], expect.any(Function)));
    expect(api.createProjectNamed).toHaveBeenCalledWith("Fresh");
  });

  it("says how many failed", async () => {
    vi.mocked(api.addPapersToProject).mockResolvedValue(1);
    setup(3);
    await userEvent.selectOptions(await screen.findByLabelText("Add to project"), "pr2");
    await userEvent.click(screen.getByRole("button", { name: "Add 3 papers" }));
    expect(await screen.findByText("Added 2 of 3 papers to Reading list; 1 failed.")).toBeInTheDocument();
  });

  it("tags the papers", async () => {
    setup(3);
    const tag = screen.getByLabelText("Tag");
    const go = screen.getByRole("button", { name: "Tag 3 papers" });
    expect(go).toBeDisabled();
    await userEvent.type(tag, " to-read ");
    await userEvent.click(go);
    await waitFor(() => expect(api.tagPapers).toHaveBeenCalledWith("to-read", ["p0", "p1", "p2"], expect.any(Function)));
    expect(await screen.findByText('Tagged 3 papers with "to-read".')).toBeInTheDocument();
  });

  it("copies BibTeX, downloads a .bib and copies the titles", async () => {
    setup(3);
    await userEvent.click(screen.getByRole("button", { name: "Copy BibTeX" }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith("@article{p0,\n}\n"));
    expect(api.fetchBibtex).toHaveBeenCalledWith(["p0", "p1", "p2"]);
    await userEvent.click(screen.getByRole("button", { name: "Download .bib" }));
    expect(await screen.findByText("Saved selection.bib.")).toBeInTheDocument();
    expect(URL.createObjectURL).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Copy titles" }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith("Synthetic paper 0\nSynthetic paper 1\nSynthetic paper 2"));
  });

  it("hands the papers to the chat, at most 20, the ones nearest the middle of the group", async () => {
    const { onAskChat } = setup(30);
    expect(screen.getByText(/takes 20 papers at a time/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ask the chat about this group" }));
    expect(onAskChat).toHaveBeenCalledTimes(1);
    expect(onAskChat.mock.calls[0][0]).toHaveLength(30);        // the page maps it with chatAttachments
  });
});

describe("confirmation above 50 papers", () => {
  it("asks before every action on 51 papers, and Cancel does nothing", async () => {
    setup(51);
    expect(screen.getByText(/each action asks once more/)).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Add to project"), "pr1");
    await userEvent.click(screen.getByRole("button", { name: "Add 51 papers" }));
    expect(api.addPapersToProject).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(api.addPapersToProject).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Add 51 papers" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm: 51 papers" }));
    await waitFor(() => expect(api.addPapersToProject).toHaveBeenCalledTimes(1));
  });

  it("tag, BibTeX, .bib and titles ask too", async () => {
    setup(120);
    await userEvent.type(screen.getByLabelText("Tag"), "x");
    for (const name of ["Tag 120 papers", "Copy BibTeX", "Download .bib", "Copy titles"]) {
      await userEvent.click(screen.getByRole("button", { name }));
      expect(screen.getByRole("button", { name: "Confirm: 120 papers" })).toBeInTheDocument();
      await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    }
    expect(api.tagPapers).not.toHaveBeenCalled();
    expect(api.fetchBibtex).not.toHaveBeenCalled();
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Copy titles" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm: 120 papers" }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1));
  });

  it("exactly 50 papers need no confirmation", async () => {
    setup(50);
    await userEvent.click(screen.getByRole("button", { name: "Copy titles" }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("button", { name: /Confirm/ })).toBeNull();
  });
});

describe("pure helpers", () => {
  const pt = (id: string, o: Partial<MapPoint> = {}): MapPoint => ({ id, x: 0, y: 0, c: 0, t: `T ${id}`, r: 0, p: [], topic: null, ...o });
  it("selectedPapers keeps library papers only, in map order", () => {
    const pts = [pt("a", { yr: 2020, s: "read" }), pt("ref", { r: 1 }), pt("b"), pt("c")];
    expect(selectedPapers(pts, new Set(["b", "ref", "a", "zzz"])).map((p) => [p.id, p.year, p.status])).toEqual([["a", 2020, "read"], ["b", null, "unread"]]);
  });
  it("composition counts by cluster, biggest first, unknown clusters as Other", () => {
    const m = composition(papers(5), clusters.slice(0, 1));
    expect(m.map((s) => [s.label, s.count])).toEqual([["Alpha topics", 3], ["Other", 2]]);
    expect(m[0].share).toBeCloseTo(0.6);
  });
  it("nearestToCentre keeps the 20 closest to the middle", () => {
    const ps = papers(100);
    const near = nearestToCentre(ps);
    expect(near).toHaveLength(20);
    expect(Math.max(...near.map((p) => p.x))).toBeLessThan(0.62);
    expect(Math.min(...near.map((p) => p.x))).toBeGreaterThan(0.38);
    expect(chatAttachments(papers(3))).toEqual([{ id: "p0", title: "Synthetic paper 0", year: 2020 }, { id: "p1", title: "Synthetic paper 1", year: 2021 }, { id: "p2", title: "Synthetic paper 2", year: 2022 }]);
    expect(titlesText(papers(2))).toBe("Synthetic paper 0\nSynthetic paper 1");
  });
});
