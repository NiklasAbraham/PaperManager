"""Synthetic world for the map explorer tests: a small library in three topic clusters (vectors in the
library namespace of the vector store, a layout with one 2D blob per topic, attribute cache), a fake graph
driver that answers the app's queries with its per-user visibility rule, and feed candidates. No database,
no model, no network."""
from __future__ import annotations

import time
from datetime import datetime, timezone

import numpy as np

from services import map_explorer as mx
from services import topic_map as tm
from services import vectorstore
from tests.feed_helpers import topic_vec
from tests.similar_helpers import Rows

CENTRES_2D = {0: (0.15, 0.15), 1: (0.85, 0.2), 2: (0.5, 0.85)}      # where each topic sits on the fake layout


class FakeGraph:
    """Answers the queries of services.topic_map (attributes, visibility) and routers.export (BibTeX by ids).
    ``project`` of a paper is a project id or None; ``members`` maps a project id to its users. A request
    without ``vis_user`` counts as an admin (everything visible)."""

    def __init__(self):
        self.papers: dict[str, dict] = {}
        self.members: dict[str, set[str]] = {}
        self.queries: list[str] = []

    def visible(self, p: dict, params: dict) -> bool:
        if "vis_user" not in params or not p["project"]:
            return True
        return params["vis_user"].lower() in {u.lower() for u in self.members.get(p["project"], set())}

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, query: str, **params):
        self.queries.append(query)
        if "AS tags" in query:                                   # topic_map.ATTR_QUERY
            return [{"id": p["id"], "title": p["title"], "year": p["year"], "status": "unread", "created": "2026-01-01T00:00:00",
                     "tags": p["tags"], "topics": [], "projects": [p["project"]] if p["project"] else []}
                    for p in self.papers.values()]
        if "RETURN x.id AS id, x.name AS name" in query:
            return [{"id": pid, "name": f"Project {pid}"} for pid in self.members]
        if "WHERE NOT (" in query and "RETURN p.id AS id" in query:       # topic_map.hidden_paper_ids
            return [{"id": p["id"]} for p in self.papers.values() if not self.visible(p, params)]
        if "MATCH (proj:Project) WHERE" in query:
            user = params.get("vis_user", "").lower()
            return [{"id": pid} for pid, users in self.members.items() if user in {u.lower() for u in users}]
        if "AS doi, p.title AS title" in query:                  # similar_search._visible_index
            return Rows({"id": p["id"], "doi": p.get("doi"), "title": p["title"]}
                        for p in self.papers.values() if self.visible(p, params))
        if "p.id IN $ids" in query and "collect(person.name)" in query:      # POST /export/bibtex
            out = []
            for pid in params["ids"]:
                p = self.papers.get(pid)
                if p and self.visible(p, params):
                    out.append({"p": {"id": p["id"], "title": p["title"], "year": p["year"], "doi": p.get("doi"),
                                      "venue": "Synthetic Venue"}, "authors": ["Ada Example", "Bob Sample"]})
            return sorted(out, key=lambda r: r["p"]["title"])
        if "RETURN p, authors" in query:                          # GET /export/bibtex (every paper, as before)
            return [{"p": {"id": p["id"], "title": p["title"], "year": p["year"], "doi": p.get("doi"), "venue": "Synthetic Venue"},
                     "authors": ["Ada Example"]} for p in sorted(self.papers.values(), key=lambda p: p["title"])]
        raise AssertionError(f"unexpected query: {query}")


class World:
    def __init__(self, n_per: int = 20, dim_model: bool = True):
        self.graph = FakeGraph()
        self.n_per = n_per
        self.ids: dict[int, list[str]] = {0: [], 1: [], 2: []}
        store = vectorstore.get_store("library")
        rng = np.random.default_rng(3)
        layout_ids, xs, ys, vecs = [], [], [], []
        for topic, (cx, cy) in CENTRES_2D.items():
            for i in range(n_per):
                pid = f"p{topic}-{i}"
                self.ids[topic].append(pid)
                self.graph.papers[pid] = {"id": pid, "title": f"Synthetic paper {pid}", "year": 2020 + i % 5, "tags": ["lib"],
                                          "project": None, "doi": None}
                layout_ids.append(pid)
                xs.append(float(np.clip(cx + rng.normal(scale=0.02), 0, 1)))
                ys.append(float(np.clip(cy + rng.normal(scale=0.02), 0, 1)))
                vecs.append(topic_vec(topic, pid))
        # a reference stub in topic 0 (never a neighbour) and a paper that is only in the graph
        self.graph.papers["ref0"] = {"id": "ref0", "title": "Cited paper", "year": 2019, "tags": ["from-references"],
                                     "project": None, "doi": None}
        layout_ids.append("ref0"); xs.append(0.16); ys.append(0.16); vecs.append(topic_vec(0, "ref0", spread=0.05))
        store.upsert(layout_ids, np.vstack(vecs), [{"kind": "paper", "source": "library"}] * len(layout_ids))
        m = store.manifest()
        self.layout = {"ids": layout_ids, "x": xs, "y": ys, "n": len(layout_ids), "model": m.model, "dim": m.dim,
                       "emb_saved_at": f"{m.generation}@{m.updated_at}", "seconds": 1.0,
                       "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.install()

    def hide(self, topic: int, project: str = "secret", members=("alice",)) -> None:
        """Put every paper of a topic into a project only ``members`` belong to."""
        self.graph.members[project] = set(members)
        for pid in self.ids[topic]:
            self.graph.papers[pid]["project"] = project

    def attrs(self) -> dict:
        return tm.fetch_attrs(self.graph)

    def install(self) -> None:
        """Layout and attribute cache as the running app would hold them."""
        a = self.attrs()
        tm._cache["layout"] = self.layout
        tm._cache["attrs"], tm._cache["attrs_hash"], tm._cache["attrs_ts"] = a, tm.attrs_hash(a), time.time()
        mx._base.update(key=None, value=None)
        mx._attrs.update(key=None, lib=None, info=None)


def candidate(n: int, topic: int, *, days_ago: float = 1.0, title: str | None = None, **kw):
    """A feed Candidate with a topic vector (set it with store.set_embeddings)."""
    from datetime import timedelta
    from services.feed.store import Candidate

    when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
    ext = f"2611.{n:05d}"
    return Candidate(id=f"arxiv:{ext}", source="arxiv", ext_id=ext, title=title or f"Feed candidate {n} topic-{topic}",
                    abstract="abstract", published=when, categories=["cs.LG"], authors=["Ada Example"],
                    url=f"https://example.invalid/{n}", **kw)


# --------------------------------------------------------------------------- fixtures (import them into a test module)

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from services.auth import get_current_user, set_request_user


@pytest.fixture
def world(monkeypatch, tmp_path):
    # The synthetic topics are tight clusters, so a floor derived from the vectors would be very high:
    # these tests pin the floor through the documented override (test_map_explorer_floor.py tests the default).
    monkeypatch.setenv("MAP_OVERLAY_MIN_SIM", "0.62")
    saved = dict(tm._cache)
    monkeypatch.setenv("TOPIC_MAP_DIR", str(tmp_path / "map"))
    monkeypatch.setenv("PAPER_FEED", "true")
    monkeypatch.setenv("PAPER_FEED_DIR", str(tmp_path / "feed"))
    from services.feed import ranking
    from services.feed.store import reset
    reset()
    ranking.forget()
    w = World()
    yield w
    reset()
    ranking.forget()
    tm._cache.clear()
    tm._cache.update(saved)
    mx._base.update(key=None, value=None)
    mx._attrs.update(key=None, lib=None, info=None)


@pytest.fixture
def app(world, monkeypatch):
    from routers import map_explorer

    monkeypatch.setattr(map_explorer, "get_driver", lambda: world.graph)
    app = FastAPI()
    app.include_router(map_explorer.router)
    app.state.user = "alice"

    async def user():                    # sets the request user the way the auth middleware does
        set_request_user(app.state.user)
        return app.state.user

    app.dependency_overrides[get_current_user] = user
    return app


@pytest.fixture
async def client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
