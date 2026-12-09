import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import * as inklingApi from "../api/inkling";
import * as wikiApi from "../api/wiki";
import type { WikiOverview, WikiPage } from "../api/wiki";
import ProjectWiki from "./ProjectWiki";

vi.mock("../api/client", () => ({ getProject: vi.fn() }));
vi.mock("../api/inkling", () => ({ getInkling: vi.fn(), setInkling: vi.fn() }));
vi.mock("../api/wiki", async (orig) => {
  const real = await orig<typeof import("../api/wiki")>();
  return {
    ...real,
    getWiki: vi.fn(), getWikiPage: vi.fn(), buildWiki: vi.fn(), saveWikiPage: vi.fn(),
    restoreWikiPage: vi.fn(), cancelWiki: vi.fn(), downloadWikiVault: vi.fn(),
  };
});

const models = [{ id: "fast" as const, label: "Claude Haiku 4.5", available: true }];

function overview(over: Partial<WikiOverview> = {}): WikiOverview {
  return {
    wiki: {
      status: "done", stage: "done", progress: 100, message: "", error: "", model: "fast", owner: "alice",
      created_at: "2026-11-29T10:00:00Z", updated_at: "2026-11-29T10:00:00Z", started_at: "",
      finished_at: "2026-11-29T10:05:00Z", ingested: 2, inbox: 0,
    },
    pages: [
      { slug: "index", kind: "index", title: "Index", summary: "", updated_at: "2026-11-29T10:05:00Z", created_at: "",
        human_edited_at: null, edited_by: null, has_previous: false, source_count: 0 },
      { slug: "ddpm", kind: "concept", title: "DDPM", summary: "Denoising diffusion.", updated_at: "2026-11-29T10:05:00Z",
        created_at: "", human_edited_at: null, edited_by: null, has_previous: false, source_count: 1 },
    ],
    pending: 0, running: false, can_edit: true, auto: true, models, default_model: "fast",
    ...over,
  };
}

const ddpm: WikiPage = {
  ...overview().pages[1],
  markdown: "## What it is\n\nNoise is removed step by step [Ho et al. 2020](/paper/p1). See [[index]].",
  papers: [{ id: "p1", title: "Denoising Diffusion Probabilistic Models", year: 2020 }],
  backlinks: [{ slug: "index", title: "Index" }],
};

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/projects/:id/wiki" element={<ProjectWiki />} />
        <Route path="/projects/:id/wiki/:slug" element={<ProjectWiki />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.mocked(client.getProject).mockResolvedValue({ id: "pr1", name: "Diffusion", papers: [] });
});

const inkling = (over: Partial<import("../api/inkling").InklingState> = {}): import("../api/inkling").InklingState => ({
  enabled: true, default: true, override: null, configured: true, model: "thinkingmachines/inkling-2-mini",
  reachable: { ok: true, ms: 120, error: "" }, can_switch: true, ...over,
});

describe("ProjectWiki", () => {
  beforeEach(() => {
    vi.mocked(inklingApi.getInkling).mockResolvedValue(inkling());
  });

  it("builds with Inkling when it is chosen, and shows its state and the model the wiki was built with", async () => {
    const withInkling = [
      { id: "fast" as const, label: "Claude Haiku 4.5", available: true },
      { id: "inkling" as const, label: "Inkling-2-Mini (own GPU)", available: true, enabled: true },
    ];
    vi.mocked(wikiApi.getWiki).mockResolvedValue(overview({ wiki: null, pages: [], models: withInkling }));
    vi.mocked(wikiApi.buildWiki).mockResolvedValue(overview({ models: withInkling, wiki: { ...overview().wiki!, model: "inkling" } }));
    vi.mocked(wikiApi.getWikiPage).mockRejectedValue(new Error('API 404: {"detail":"Page not found"}'));
    renderAt("/projects/pr1/wiki");
    expect(await screen.findByText(/Inkling on · reachable, 120 ms/)).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Model"), "inkling");
    await userEvent.click(screen.getByRole("button", { name: "Build wiki" }));
    expect(wikiApi.buildWiki).toHaveBeenCalledWith("pr1", "inkling", false);
    expect(await screen.findByText(/model: Inkling-2-Mini \(own GPU\)/)).toBeInTheDocument();
  });

  it("switches Inkling off from the page and greys the option out", async () => {
    const off = [
      { id: "fast" as const, label: "Claude Haiku 4.5", available: true },
      { id: "inkling" as const, label: "Inkling-2-Mini (own GPU)", available: false, enabled: false },
    ];
    vi.mocked(wikiApi.getWiki)
      .mockResolvedValueOnce(overview({ wiki: null, pages: [] }))
      .mockResolvedValue(overview({ wiki: null, pages: [], models: off }));
    vi.mocked(wikiApi.getWikiPage).mockRejectedValue(new Error('API 404: {"detail":"Page not found"}'));
    vi.mocked(inklingApi.setInkling).mockResolvedValue(inkling({ enabled: false, override: false }));
    renderAt("/projects/pr1/wiki");
    await userEvent.click(await screen.findByRole("switch", { name: "Inkling" }));
    expect(inklingApi.setInkling).toHaveBeenCalledWith(false);
    expect(await screen.findByText(/Inkling off/)).toBeInTheDocument();
    expect(await screen.findByRole("option", { name: "Inkling-2-Mini (own GPU) (switched off)" })).toBeDisabled();
  });

  it("does not offer the switch to a non-admin", async () => {
    vi.mocked(inklingApi.getInkling).mockResolvedValue(inkling({ can_switch: false }));
    vi.mocked(wikiApi.getWiki).mockResolvedValue(overview({ wiki: null, pages: [] }));
    vi.mocked(wikiApi.getWikiPage).mockRejectedValue(new Error("x"));
    renderAt("/projects/pr1/wiki");
    expect(await screen.findByText(/Inkling on/)).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Inkling" })).not.toBeInTheDocument();
  });

  it("offers to build a wiki when there is none", async () => {
    vi.mocked(wikiApi.getWiki).mockResolvedValue(overview({ wiki: null, pages: [] }));
    vi.mocked(wikiApi.buildWiki).mockResolvedValue(overview({ wiki: { ...overview().wiki!, status: "queued" }, running: true }));
    vi.mocked(wikiApi.getWikiPage).mockRejectedValue(new Error('API 404: {"detail":"Page not found"}'));
    renderAt("/projects/pr1/wiki");
    await userEvent.click(await screen.findByRole("button", { name: "Build wiki" }));
    expect(wikiApi.buildWiki).toHaveBeenCalledWith("pr1", "fast", false);
    // the first batch is still being written: the index does not exist yet
    expect(await screen.findByText(/has not been written yet/)).toBeInTheDocument();
  });

  it("shows a page with its citations, sources and backlinks", async () => {
    vi.mocked(wikiApi.getWiki).mockResolvedValue(overview());
    vi.mocked(wikiApi.getWikiPage).mockResolvedValue(ddpm);
    renderAt("/projects/pr1/wiki/ddpm");
    expect(await screen.findByRole("heading", { name: "DDPM" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ho et al. 2020" })).toHaveAttribute("href", "/paper/p1");
    expect(screen.getByRole("link", { name: "Denoising Diffusion Probabilistic Models (2020)" })).toHaveAttribute("href", "/paper/p1");
    expect(screen.getByRole("heading", { name: "Linked from" })).toBeInTheDocument();
    expect(wikiApi.getWikiPage).toHaveBeenCalledWith("pr1", "ddpm");
  });

  it("saves a hand edit", async () => {
    vi.mocked(wikiApi.getWiki).mockResolvedValue(overview());
    vi.mocked(wikiApi.getWikiPage).mockResolvedValue(ddpm);
    vi.mocked(wikiApi.saveWikiPage).mockResolvedValue({ ...ddpm, markdown: "My text", human_edited_at: "2026-11-29T11:00:00Z" });
    renderAt("/projects/pr1/wiki/ddpm");
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const box = screen.getByRole("textbox", { name: "Page markdown" });
    await userEvent.clear(box);
    await userEvent.type(box, "My text");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(wikiApi.saveWikiPage).toHaveBeenCalledWith("pr1", "ddpm", "My text"));
    expect(await screen.findByText("My text")).toBeInTheDocument();
    expect(screen.getByText(/edited by hand/)).toBeInTheDocument();
  });
});
