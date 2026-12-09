"""Closeness of new papers to each project and to the library: the numpy core, /feed?project=, the MCP service.
Synthetic data, no network, no database."""
from __future__ import annotations

import json

import numpy as np
import pytest

from services import similar_search as ss
from services.feed import library, project_feed, projects
from services.feed.config import FeedConfig
from services.library_lookup import build_index
from tests.feed_helpers import DIM, topic_vec
from tests.test_feed_router import app, choose, client, lib, put, st  # noqa: F401 — fixtures


# ── the core ──────────────────────────────────────────────────────────────────

def test_score_is_the_mean_of_the_three_highest_cosines():
    mat = np.eye(4, DIM, dtype=np.float32)
    x = np.zeros((1, DIM), dtype=np.float32)
    x[0, :4] = [0.9, 0.6, 0.3, 0.1]
    c, near = projects.score(x, list("abcd"), mat)
    assert c[0] == pytest.approx((0.9 + 0.6 + 0.3) / 3) and near[0] == 0


def test_score_leaves_out_the_paper_a_candidate_is():
    mat = np.eye(4, DIM, dtype=np.float32)
    x = np.zeros((1, DIM), dtype=np.float32)
    x[0, :4] = [1.0, 0.5, 0.4, 0.3]
    c, near = projects.score(x, list("abcd"), mat, exclude=["a"])
    assert near[0] == 1 and c[0] == pytest.approx(0.4, abs=1e-6)


def test_percentile_spans_zero_to_one_hundred_and_ties_share_the_lower_place():
    assert list(projects.percentile(np.array([0.1, 0.5, 0.3, 0.9]))) == pytest.approx([0, 100 * 2 / 3, 100 / 3, 100])
    assert list(projects.percentile(np.array([0.5, 0.5, 0.9]))) == [0, 0, 100]
    assert list(projects.percentile(np.array([0.7]))) == [100] and len(projects.percentile(np.zeros(0))) == 0


def test_a_project_with_too_few_vectors_is_not_scored():
    vec = {f"p{i}": topic_vec(0, f"p{i}") for i in range(2)}
    members = [{"id": "a", "name": "A", "paper_ids": ["p0", "p1", "p9"]}]
    assert projects.build_groups(members, vec.get) == []


def test_find_project_by_id_name_or_the_one_name_containing_it():
    ms = [{"id": "x1", "name": "Protein Design"}, {"id": "x2", "name": "Protein Folding"}, {"id": "x3", "name": "Chemistry"}]
    assert projects.find_project(ms, "x2")["name"] == "Protein Folding"
    assert projects.find_project(ms, "chemistry")["id"] == "x3"
    assert projects.find_project(ms, "design")["id"] == "x1"
    assert projects.find_project(ms, "protein") is None and projects.find_project(ms, "") is None


# ── /feed ─────────────────────────────────────────────────────────────────────

def two_projects(lib):
    for i in range(4):
        lib.add(f"a{i}", 1)
        lib.add(f"b{i}", 4)
    lib.project("pa", "Alpha", [f"a{i}" for i in range(4)])
    lib.project("pb", "Beta", [f"b{i}" for i in range(4)])
    lib.project("pc", "Tiny", ["a0"])


async def test_items_carry_library_and_project_closeness(client, st, lib):
    two_projects(lib)
    on_a = put(st, 1, 1)
    on_b = put(st, 2, 4)
    await choose(client)
    r = (await client.get("/feed")).json()
    assert [p["id"] for p in r["projects"]] == ["pa", "pb"]            # Tiny has too few papers
    assert r["projects"][0] == {"id": "pa", "name": "Alpha", "n_papers": 4, "embedded": 4}
    item = {i["id"]: i for i in r["items"]}
    assert item[on_a]["projects"][0]["id"] == "pa" and item[on_b]["projects"][0]["id"] == "pb"
    first = item[on_a]["projects"][0]
    assert first["percentile"] == 100 and first["nearest"]["paper_id"].startswith("a")
    assert first["closeness"] > item[on_a]["projects"][1]["closeness"]
    assert 0 <= item[on_a]["library_closeness"]["percentile"] <= 100


async def test_project_ranks_by_its_closeness_and_leads_each_projects_list(client, st, lib):
    two_projects(lib)
    a = [put(st, i, 1, hours=40) for i in range(3)]
    b = [put(st, 10 + i, 4, hours=1) for i in range(3)]
    await choose(client)
    ids = lambda r: [i["id"] for i in r["items"]]  # noqa: E731
    by_a = (await client.get("/feed", params={"project": "Alpha"})).json()
    assert set(ids(by_a)[:3]) == set(a) and by_a["project"] == "pa" and by_a["sort"] == "project"
    assert all(i["projects"][0]["id"] == "pa" for i in by_a["items"])
    by_b = (await client.get("/feed", params={"project": "pb"})).json()
    assert set(ids(by_b)[:3]) == set(b)


async def test_unknown_or_tiny_project_is_a_404(client, st, lib):
    two_projects(lib)
    put(st, 1, 1)
    await choose(client)
    assert (await client.get("/feed", params={"project": "Nope"})).status_code == 404
    r = await client.get("/feed", params={"project": "Tiny"})
    assert r.status_code == 404 and "fewer than" in r.json()["detail"]
    assert (await client.get("/feed", params={"sort": "bogus"})).status_code == 422


async def test_sort_by_library_closeness(client, st, lib):
    for i in range(5):
        lib.add(f"a{i}", 1)
    near = put(st, 1, 1, hours=30)
    far = put(st, 2, 6, hours=1)
    await choose(client)
    r = (await client.get("/feed", params={"sort": "library"})).json()
    assert r["sort"] == "library" and [i["id"] for i in r["items"]][:2] == [near, far]


async def test_an_owned_paper_is_not_its_own_neighbour_and_ranks_last(client, st, lib):
    two_projects(lib)
    lib.add("own", 1, doi="10.1/own")
    lib.projects["pa"] = ("Alpha", lib.projects["pa"][1] + ["own"])
    cid = put(st, 1, 1, hours=2, doi="10.1/own")
    put(st, 2, 1, hours=3)
    await choose(client)
    r = (await client.get("/feed", params={"project": "pa"})).json()
    assert r["items"][-1]["id"] == cid and r["items"][-1]["in_library"]
    assert r["items"][-1]["projects"][0]["nearest"]["paper_id"] != "own"


async def test_project_failure_does_not_break_the_feed(client, st, lib, monkeypatch):
    put(st, 1, 1)
    await choose(client)
    monkeypatch.setattr(library, "project_members", lambda d: (_ for _ in ()).throw(RuntimeError("db down")))
    r = (await client.get("/feed")).json()
    assert r["total"] == 1 and r["projects"] == [] and r["items"][0]["projects"] == []


async def test_trending_items_carry_project_closeness_too(client, st, lib):
    two_projects(lib)
    cid = put(st, 1, 1)
    st.set_trending("alphaxiv:7 Days", [(cid, {"votes": 1, "visits": 2})])
    r = (await client.get("/feed/trending")).json()
    assert r["items"][0]["projects"][0]["id"] == "pa"


# ── the MCP service ───────────────────────────────────────────────────────────

class FakeLibStore:
    def __init__(self, vecs):
        self.vecs = vecs

    def get(self, ids):
        return {i: (self.vecs[i], {}) for i in ids if i in self.vecs}


@pytest.fixture
def mcp_world(st, lib, monkeypatch):
    two_projects(lib)
    monkeypatch.setattr(ss, "_library_store", lambda follow: (FakeLibStore(lib.vecs), None))
    monkeypatch.setattr(ss, "_visible_index", lambda drv: build_index([[r["id"], r.get("doi"), r.get("title")] for r in lib.rows]))
    monkeypatch.setenv("PM_NO_EMBEDDER", "1")
    return lib


def choose_lg(st):
    st.set_config("alice", FeedConfig(arxiv_categories=["cs.LG"]))


def test_project_feed_ranks_new_papers_for_one_project(st, mcp_world):
    a = put(st, 1, 1, hours=40)
    put(st, 2, 4, hours=1)
    b2 = put(st, 3, 4, hours=2)
    choose_lg(st)
    res = project_feed.project_feed("alice", "beta", days=7, k=2, driver=object())
    assert res["available"] and res["project"]["name"] == "Beta" and res["pool"] == 3
    assert [h["id"] for h in res["hits"]][0] in {b2, "arxiv:2611.00002"} and a not in [h["id"] for h in res["hits"]]
    h = res["hits"][0]
    assert h["percentile"] == 100 and h["nearest_in_project"]["paper_id"].startswith("b") and "library_closeness" in h
    assert h["nearest_in_project"]["url"].endswith(f"/paper/{h['nearest_in_project']['paper_id']}")


def test_project_feed_errors_and_unavailable(st, mcp_world, monkeypatch):
    put(st, 1, 1)
    choose_lg(st)
    with pytest.raises(ss.InvalidRequest, match="No project"):
        project_feed.project_feed("alice", "nope", driver=object())
    with pytest.raises(ss.InvalidRequest, match="fewer than"):
        project_feed.project_feed("alice", "Tiny", driver=object())
    with pytest.raises(ss.InvalidRequest, match="days"):
        project_feed.project_feed("alice", "Alpha", days=99, driver=object())
    monkeypatch.setattr(ss, "_library_store", lambda follow: (None, "the library index has not been built yet"))
    res = project_feed.project_feed("alice", "Alpha", driver=object())
    assert res["available"] is False and "library index" in res["reason"]


def test_projects_overview_lists_every_project(st, mcp_world):
    put(st, 1, 1)
    put(st, 2, 4)
    choose_lg(st)
    res = project_feed.projects_overview("alice", days=7, per_project=1, driver=object())
    by = {p["name"]: p for p in res["projects"]}
    assert set(by) == {"Alpha", "Beta", "Tiny"} and "note" in by["Tiny"] and "hits" not in by["Tiny"]
    assert len(by["Alpha"]["hits"]) == 1 and by["Alpha"]["hits"][0]["percentile"] == 100
    assert res["library"] and res["pool"] == 2


def test_the_tools_return_compact_json(st, mcp_world, monkeypatch):
    import asyncio

    from mcp.server.fastmcp import FastMCP

    from tools import feed_tools

    put(st, 1, 4)
    choose_lg(st)
    monkeypatch.setattr(project_feed.ss, "_driver", lambda d=None: object())
    monkeypatch.setattr(feed_tools, "_user", lambda: "alice")
    mcp = FastMCP("t")
    feed_tools.register(mcp)
    out = asyncio.run(mcp.call_tool("feed_for_project", {"project": "Beta"}))
    text = out[0][0].text if isinstance(out, tuple) else out[0].text
    assert json.loads(text)["hits"] and "\n" not in text
    bad = asyncio.run(mcp.call_tool("feed_for_project", {"project": "nope"}))
    assert "error" in json.loads(bad[0][0].text if isinstance(bad, tuple) else bad[0].text)


def test_nothing_chosen_on_the_feed_page_says_so(st, mcp_world):
    put(st, 1, 4)
    res = project_feed.project_feed("alice", "Beta", driver=object())
    assert res["hits"] == [] and "categories" in res["note"]
