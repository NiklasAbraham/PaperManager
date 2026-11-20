import { useEffect } from "react";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import TopicMapPage from "./TopicMapPage";
import * as api from "../components/dashboard/explorerApi";
import type { FeedOverlay, FeedPoint } from "../components/dashboard/explorerApi";
import type { TopicMapData } from "../components/dashboard/api";

vi.mock("../components/dashboard/explorerApi", async (orig) => ({
  ...(await orig<typeof import("../components/dashboard/explorerApi")>()),
  fetchFeedEnabled: vi.fn(), fetchFeedOverlay: vi.fn(), placeIdea: vi.fn(), addFeedCandidate: vi.fn(),
  listProjectsLite: vi.fn().mockResolvedValue([]),
}));

const mapData: TopicMapData = {
  state: "ready",
  points: [
    { id: "a", x: 0.2, y: 0.2, c: 0, t: "Paper A", r: 0, p: [], topic: null, yr: 2020, s: "read" },
    { id: "b", x: 0.3, y: 0.3, c: 1, t: "Paper B", r: 0, p: [], topic: null, yr: 2022, s: "unread" },
  ],
  clusters: [{ id: 0, label: "Alpha", color: "#2a78d6", x: 0.2, y: 0.2, size: 1, library: 1 }, { id: 1, label: "Beta", color: "#eb6834", x: 0.3, y: 0.3, size: 1, library: 1 }],
  projects: [],
};
vi.mock("../components/dashboard/useTopicMapData", () => ({ useTopicMapData: () => ({ map: mapData, status: "ready", reclustering: false }) }));

type MapProps = {
  colorMode: string; overlay: { feed: FeedPoint[]; ideas: { label: string; placed: boolean }[] } | null; selectTool: string; selected: ReadonlySet<string> | null;
  onSelect: (hit: { papers: string[]; feed: string[]; click: boolean }, additive: boolean) => void;
};
let mapProps: MapProps;
vi.mock("../components/dashboard/TopicMap", () => ({ default: (p: MapProps) => { mapProps = p; return <div data-testid="map" />; } }));

const feedPoint = (id: string): FeedPoint =>
  ({ id, x: 0.25, y: 0.25, t: `Candidate ${id}`, a: ["Ada Example"], d: "2026-11-19", s: "arxiv", u: "https://example.invalid/" + id, lib: null, sc: null, nn: "a" });
const overlayOf = (points: FeedPoint[]): FeedOverlay => ({
  state: "ready", days: 7, candidates: points.length + 1, placed: points.length, not_placed: 1, truncated: 0,
  scoring: { mode: null, applied: false, note: null }, points,
});

const seen: { search: string; chatState: unknown } = { search: "", chatState: null };
const record = (l: { search: string; state: unknown }) => { seen.search = l.search; seen.chatState = l.state; };
function Where() { const l = useLocation(); useEffect(() => record(l)); return null; }
function Chat() { const l = useLocation(); useEffect(() => record(l)); return <p>chat page</p>; }

function setup(url = "/topic-map") {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Where />
      <Routes><Route path="/topic-map" element={<TopicMapPage />} /><Route path="/knowledge" element={<Chat />} /></Routes>
    </MemoryRouter>);
}

beforeEach(() => {
  vi.clearAllMocks();
  seen.search = ""; seen.chatState = null;
  vi.mocked(api.fetchFeedEnabled).mockResolvedValue(false);
  vi.mocked(api.fetchFeedOverlay).mockResolvedValue(overlayOf([feedPoint("f1"), feedPoint("f2")]));
  vi.mocked(api.addFeedCandidate).mockResolvedValue({ id: "f1", my_label: 1, paper_id: "new" });
  vi.mocked(api.listProjectsLite).mockResolvedValue([]);
});

const IDEA = "A title of a paper that does not exist yet.\nAn abstract long enough to be placed. " + "filler ".repeat(30) + "TAILMARKER";

describe("old links and the URL", () => {
  it("an old link renders with its settings and the page writes nothing to the address", async () => {
    setup("/topic-map?color=year&k=9&q=alpha&refs=0");
    await screen.findByTestId("map");
    expect(mapProps.colorMode).toBe("year");
    expect(seen.search).toBe("?color=year&k=9&q=alpha&refs=0");          // untouched
    expect(mapProps.selectTool).toBe("off");
    expect(mapProps.overlay).toBeNull();
    expect(screen.getByRole("button", { name: "Export PNG" })).toBeEnabled();
  });

  it("changing a map setting keeps the others and adds no explorer keys", async () => {
    setup("/topic-map?color=status&refs=0");
    await screen.findByTestId("map");
    await userEvent.click(screen.getByRole("button", { name: "Year" }));
    expect(new URLSearchParams(seen.search).toString()).toBe("color=year&refs=0");
  });
});

describe("feed layer toggle", () => {
  it("is hidden and never fetches when the feed is off, even with feed=1 in the link", async () => {
    setup("/topic-map?feed=1");
    await screen.findByTestId("map");
    await waitFor(() => expect(api.fetchFeedEnabled).toHaveBeenCalled());
    expect(screen.queryByLabelText("Feed layer")).toBeNull();
    expect(screen.queryByRole("checkbox", { name: /feed candidates/i })).toBeNull();
    expect(api.fetchFeedOverlay).not.toHaveBeenCalled();
    expect(mapProps.overlay).toBeNull();
    expect(screen.getByLabelText("Place an idea")).toBeInTheDocument();       // the rest of the explorer works without the feed
  });

  it("is shown when the feed is on; switching it on puts feed=1 in the address and draws the candidates", async () => {
    vi.mocked(api.fetchFeedEnabled).mockResolvedValue(true);
    setup();
    const box = await screen.findByRole("checkbox", { name: /Show feed candidates/ });
    expect(api.fetchFeedOverlay).not.toHaveBeenCalled();                      // nothing is requested until it is switched on
    await userEvent.click(box);
    expect(new URLSearchParams(seen.search).toString()).toBe("feed=1");
    await waitFor(() => expect(api.fetchFeedOverlay).toHaveBeenCalledWith(7, 0));
    await waitFor(() => expect(mapProps.overlay?.feed.map((f) => f.id)).toEqual(["f1", "f2"]));
    expect(await screen.findByText("2 placed · 1 candidate not placed")).toBeInTheDocument();
    expect(screen.getByLabelText("Overlays")).toHaveTextContent("Feed candidates (2, approximate positions)");
    expect(screen.getByText(/Positions of overlay points are approximate/)).toBeInTheDocument();
    await userEvent.click(box);
    expect(seen.search).toBe("");
    expect(mapProps.overlay).toBeNull();
  });

  it("a link with feed=1 opens with the layer on; the day window and score floor ride in the address", async () => {
    vi.mocked(api.fetchFeedEnabled).mockResolvedValue(true);
    setup("/topic-map?feed=1&fd=14&fs=0.4");
    await waitFor(() => expect(api.fetchFeedOverlay).toHaveBeenCalledWith(14, 0.4));
    expect(screen.getByRole("checkbox", { name: /Show feed candidates/ })).toBeChecked();
  });

  it("Reset clears the feed layer too", async () => {
    vi.mocked(api.fetchFeedEnabled).mockResolvedValue(true);
    setup("/topic-map?feed=1&fd=3&color=year");
    await screen.findByRole("checkbox", { name: /Show feed candidates/ });
    await userEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(seen.search).toBe("");
  });

  it("says when the map is being recomputed instead of showing wrong positions", async () => {
    vi.mocked(api.fetchFeedEnabled).mockResolvedValue(true);
    vi.mocked(api.fetchFeedOverlay).mockResolvedValue({ ...overlayOf([]), state: "unavailable", reason: "the feed has no vectors yet" });
    setup("/topic-map?feed=1");
    expect(await screen.findByText(/Not available: the feed has no vectors yet\./)).toBeInTheDocument();
    expect(mapProps.overlay).toBeNull();
  });
});

describe("ideas", () => {
  const placed = { state: "ready" as const, placed: true, x: 0.3, y: 0.3, mode: "document" as const,
    neighbours: [{ id: "a", score: 0.91, x: 0.2, y: 0.2, title: "Paper A", year: 2020, status: "read" as const }] };

  it("places an idea, lists its nearest papers and keeps the text out of the address", async () => {
    vi.mocked(api.placeIdea).mockResolvedValue(placed);
    setup();
    const box = await screen.findByRole("textbox", { name: "Title and abstract of the idea" });
    const go = screen.getByRole("button", { name: "Place on map" });
    expect(go).toBeDisabled();
    await userEvent.type(box, "too short");
    expect(go).toBeDisabled();
    await userEvent.clear(box);
    await userEvent.click(box);
    await userEvent.paste(IDEA);
    await userEvent.click(go);
    await waitFor(() => expect(api.placeIdea).toHaveBeenCalledWith(IDEA));
    await waitFor(() => expect(mapProps.overlay?.ideas.map((i) => i.label)).toEqual(["Idea 1"]));
    expect(seen.search).toBe("");
    expect(box).toHaveValue("");                                              // the text is not kept
    const list = screen.getByRole("list", { name: "Ideas on the map" });
    expect(within(list).getByText("Idea 1")).toBeInTheDocument();
    expect(within(list).getByText("0.91")).toBeInTheDocument();
    expect(within(list).getByRole("button", { name: "Paper A" })).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("TAILMARKER");              // only a short preview is kept, never the whole text
    await userEvent.click(screen.getByRole("button", { name: "Remove Idea 1" }));
    expect(mapProps.overlay).toBeNull();
  });

  it("allows five ideas at most", async () => {
    vi.mocked(api.placeIdea).mockResolvedValue(placed);
    setup();
    const box = await screen.findByRole("textbox", { name: "Title and abstract of the idea" });
    for (let i = 0; i < 5; i++) {
      await userEvent.click(box); await userEvent.paste(IDEA + i);
      await userEvent.click(screen.getByRole("button", { name: "Place on map" }));
      await waitFor(() => expect(mapProps.overlay?.ideas).toHaveLength(i + 1));
    }
    expect(screen.getByText(/5 ideas are on the map; remove one/)).toBeInTheDocument();
    await userEvent.click(box); await userEvent.paste(IDEA);
    expect(screen.getByRole("button", { name: "Place on map" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Remove Idea 2" }));
    await userEvent.click(screen.getByRole("button", { name: "Place on map" }));
    await waitFor(() => expect(mapProps.overlay?.ideas.map((i) => i.label)).toContain("Idea 2"));
  });

  it("shows why an idea could not be placed", async () => {
    vi.mocked(api.placeIdea).mockResolvedValue({ state: "building", reason: "the map is being rebuilt", neighbours: [] });
    setup();
    await userEvent.click(await screen.findByRole("textbox", { name: "Title and abstract of the idea" }));
    await userEvent.paste(IDEA);
    await userEvent.click(screen.getByRole("button", { name: "Place on map" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The map is being recomputed");
    expect(mapProps.overlay).toBeNull();
  });
});

describe("selection", () => {
  it("opens the panel when papers are selected, keeps it out of the address and clears on Esc", async () => {
    setup("/topic-map?color=year");
    await screen.findByTestId("map");
    act(() => mapProps.onSelect({ papers: ["a", "b"], feed: [], click: false }, false));
    expect(await screen.findByRole("heading", { name: "2 papers selected" })).toBeInTheDocument();
    expect(mapProps.selected?.has("a")).toBe(true);
    expect(seen.search).toBe("?color=year");
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("selection-panel")).toBeNull());
    expect(mapProps.selected?.size ?? 0).toBe(0);
  });

  it("shift adds, a click toggles, an empty click clears", async () => {
    setup();
    await screen.findByTestId("map");
    act(() => mapProps.onSelect({ papers: ["a"], feed: [], click: false }, false));
    act(() => mapProps.onSelect({ papers: ["b"], feed: [], click: false }, true));
    expect([...(mapProps.selected ?? [])].sort()).toEqual(["a", "b"]);
    act(() => mapProps.onSelect({ papers: ["a"], feed: [], click: true }, true));
    expect([...(mapProps.selected ?? [])]).toEqual(["b"]);
    act(() => mapProps.onSelect({ papers: [], feed: [], click: true }, false));
    expect(mapProps.selected?.size ?? 0).toBe(0);
  });

  it("the Select button turns the tool on and lets you pick lasso or box", async () => {
    setup();
    await screen.findByTestId("map");
    const select = screen.getByRole("button", { name: "Select" });
    expect(select).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(select);
    expect(mapProps.selectTool).toBe("lasso");
    await userEvent.click(screen.getByRole("button", { name: "Box" }));
    expect(mapProps.selectTool).toBe("box");
    await userEvent.click(select);
    expect(mapProps.selectTool).toBe("off");
  });

  it("'Ask the chat about this group' opens the knowledge chat with the papers attached (navigation state, not the address)", async () => {
    setup();
    await screen.findByTestId("map");
    act(() => mapProps.onSelect({ papers: ["a", "b"], feed: [], click: false }, false));
    await userEvent.click(await screen.findByRole("button", { name: "Ask the chat about this group" }));
    expect(await screen.findByText("chat page")).toBeInTheDocument();
    expect(seen.chatState).toEqual({ attach: [{ id: "a", title: "Paper A", year: 2020 }, { id: "b", title: "Paper B", year: 2022 }] });
    expect(seen.search).toBe("");
  });

  it("selected feed candidates are listed apart from papers", async () => {
    vi.mocked(api.fetchFeedEnabled).mockResolvedValue(true);
    setup("/topic-map?feed=1");
    await waitFor(() => expect(mapProps.overlay?.feed).toHaveLength(2));
    act(() => mapProps.onSelect({ papers: ["a"], feed: ["f1"], click: false }, false));
    expect(await screen.findByText("and 1 feed candidate")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Feed candidates in the selection" })).toHaveTextContent("Candidate f1");
  });
});
