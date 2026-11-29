"""alphaXiv trending: parsing, the pull, and the /feed/trending routes. Synthetic data, no network."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from routers import feed as feed_router
from services.auth import get_current_user
from services.feed import pipeline, ranking, sources
from services.feed.store import get_store, reset
from tests.feed_helpers import fake_embed
from tests.test_feed_router import lib  # noqa: F401 — fixture


def page(n0: int, n: int) -> dict:
    papers = [{"universal_paper_id": f"2611.{i:05d}", "title": f"Trending {i} topic-{i % 3}",
               "abstract": "abstract topic-1", "authors": ["Ada Example"],
               "first_publication_date": "2026-11-20T10:00:00.000Z",
               "topics": ["Computer Science", "cs.LG"],
               "metrics": {"visits_count": {"all": 100 - i}, "public_total_votes": 10 + i}}
              for i in range(n0, n0 + n)]
    papers.append({"universal_paper_id": "", "title": "PDF-only upload"})
    return {"papers": papers}


class Resp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


def fake_get(pages: list[dict]):
    calls = []

    def get(url, params):
        calls.append(params)
        return Resp(pages[params["pageNum"]] if params["pageNum"] < len(pages) else {"papers": []})
    get.calls = calls
    return get


def test_parse_keeps_rank_and_skips_papers_without_arxiv_id():
    got = sources.parse_alphaxiv(page(1, 3))
    assert [c.id for c, _ in got] == ["arxiv:2611.00001", "arxiv:2611.00002", "arxiv:2611.00003"]
    c, meta = got[0]
    assert c.source == "arxiv" and c.url == "https://arxiv.org/abs/2611.00001"
    assert c.categories == ["cs.LG"] and meta == {"votes": 11, "visits": 99}


def test_fetch_pages_until_limit_and_rejects_bad_interval():
    get = fake_get([page(1, 20), page(21, 20), page(41, 20)])
    got, err = sources.fetch_alphaxiv_trending("7 Days", 30, get=get)
    assert err is None and len(got) == 30 and len(get.calls) == 2
    assert get.calls[0]["interval"] == "7 Days" and get.calls[0]["sort"] == "Hot"
    assert sources.fetch_alphaxiv_trending("2 Days", 5, get=get)[1]


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setenv("PAPER_FEED", "true")
    monkeypatch.setenv("PAPER_FEED_DIR", str(tmp_path / "feed"))
    reset()
    ranking.forget()
    yield get_store()
    ranking.forget()
    reset()


def test_pull_stores_embeds_and_remembers_the_order(st):
    res = pipeline.pull_trending("7 Days", 5, embed=fake_embed, get=fake_get([page(1, 20)]))
    assert res == {"fetched": 5, "new": 5, "embedded": 5, "error": None}
    assert [t["id"] for t in st.trending("alphaxiv:7 Days")] == [f"arxiv:2611.{i:05d}" for i in range(1, 6)]
    # a second pull replaces the list, does not duplicate candidates
    pipeline.pull_trending("7 Days", 2, embed=fake_embed, get=fake_get([page(4, 20)]))
    assert [t["id"] for t in st.trending("alphaxiv:7 Days")] == ["arxiv:2611.00004", "arxiv:2611.00005"]
    assert st.counts()["candidates"] == 5


async def test_routes_return_the_list_with_neighbours(st, lib, monkeypatch):  # noqa: F811
    lib.add("p1", 1, mine=True)
    lib.add("p2", 2, mine=True)
    app = FastAPI()
    app.include_router(feed_router.router)
    app.dependency_overrides[get_current_user] = lambda: "alice"
    real = pipeline.pull_trending
    monkeypatch.setattr(pipeline, "pull_trending",
                        lambda interval, limit: real(interval, limit, embed=fake_embed, get=fake_get([page(1, 20)])))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.get("/feed/trending")).json()["items"] == []
        r = await c.post("/feed/trending/pull", json={"interval": "7 Days", "limit": 4})
        assert r.status_code == 200, r.text
        body = r.json()
        assert [it["rank"] for it in body["items"]] == [1, 2, 3, 4]
        assert body["items"][0]["votes"] == 11 and body["items"][0]["neighbours"]
        assert body["pulled_at"] and body["pull"]["fetched"] == 4
        again = (await c.get("/feed/trending", params={"interval": "7 Days"})).json()
        assert [it["id"] for it in again["items"]] == [it["id"] for it in body["items"]]
        assert (await c.post("/feed/trending/pull", json={"interval": "1 Day"})).status_code == 422
