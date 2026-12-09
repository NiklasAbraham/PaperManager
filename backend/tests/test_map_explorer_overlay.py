"""The map explorer's overlay endpoints: feed layer and query star. Synthetic library, fake graph, no model."""
from __future__ import annotations

import logging

import numpy as np
import pytest

from services import map_explorer as mx
from services import topic_map as tm
from services import vectorstore
from services.feed import config, ranking
from services.feed.store import get_store
from services.vectorstore.model_config import ModelSpec
from tests.feed_helpers import topic_vec
from tests.map_explorer_helpers import CENTRES_2D, app, candidate, client, world  # noqa: F401  (fixtures)
from tests.similar_helpers import patch_embedder

TEXT = "A title about topic one.\n" + "A paragraph of an abstract that is long enough to count. " * 3
FEED = "/stats/topic-map/overlay/feed"
QUERY = "/stats/topic-map/overlay/query"


def near(point, topic, tol=0.06):
    cx, cy = CENTRES_2D[topic]
    return abs(point["x"] - cx) < tol and abs(point["y"] - cy) < tol


def put(n, topic, **kw):
    st = get_store()
    c = candidate(n, topic, **kw)
    st.upsert_candidates([c])
    st.set_embeddings({c.id: topic_vec(topic, c.id)})
    return c.id


# ── feed layer ────────────────────────────────────────────────────────────────

async def test_feed_candidates_are_placed_near_their_library_neighbours(client, world):
    ids = {t: put(t, t) for t in (0, 1, 2)}
    r = await client.get(FEED)
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "ready" and body["candidates"] == 3 and body["placed"] == 3 and body["not_placed"] == 0
    by_id = {p["id"]: p for p in body["points"]}
    for t, cid in ids.items():
        assert near(by_id[cid], t)
    p = by_id[ids[1]]
    assert set(p) == {"id", "x", "y", "t", "a", "d", "s", "u", "lib", "sc", "nn"}
    assert p["s"] == "arxiv" and p["u"].startswith("https://") and p["lib"] is None and p["sc"] is None
    assert p["nn"].startswith("p1-")                            # nearest library paper, a real library paper


async def test_candidates_without_a_neighbour_above_the_floor_are_left_off_and_counted(client, world):
    put(1, 1)
    put(2, 6)                                                   # a topic the library has nothing on
    put(3, 7)
    body = (await client.get(FEED)).json()
    assert body["candidates"] == 3 and body["placed"] == 1 and body["not_placed"] == 2
    assert [p["id"] for p in body["points"]] == ["arxiv:2611.00001"]
    loose = (await client.get(FEED, params={"min_sim": 0.0})).json()            # no floor: everything is placed
    assert loose["placed"] == 3 and loose["not_placed"] == 0


async def test_days_filter_and_dismissed_candidates(client, world):
    fresh, old, gone = put(1, 1, days_ago=1), put(2, 1, days_ago=10), put(3, 2, days_ago=2)
    get_store().set_label("alice", gone, 0)                      # dismissed
    ids = lambda b: {p["id"] for p in b["points"]}
    assert ids((await client.get(FEED, params={"days": 7})).json()) == {fresh}
    assert ids((await client.get(FEED, params={"days": 30})).json()) == {fresh, old}
    assert (await client.get(FEED, params={"days": 31})).status_code == 422
    assert (await client.get(FEED, params={"days": 0})).status_code == 422


async def test_k_and_floor_are_validated(client, world):
    for q in ({"k": 0}, {"k": 21}, {"min_sim": 1.5}, {"min_score": -0.1}):
        assert (await client.get(FEED, params=q)).status_code == 422


async def test_owned_candidates_carry_their_library_paper_id(client, world):
    world.graph.papers["p1-0"]["title"] = "Feed candidate 1 topic-1"
    world.install()
    put(1, 1)
    body = (await client.get(FEED)).json()
    assert body["points"][0]["lib"] == "p1-0"


async def test_min_score_uses_the_ranked_digest_when_there_is_one(client, world, monkeypatch):
    a, b, c = put(1, 1), put(2, 1), put(3, 2)
    digest = {"mode": "classifier", "items": [{"id": a, "score": 0.9}, {"id": b, "score": 0.2}, {"id": c, "score": 0.6}]}
    monkeypatch.setattr(ranking, "digest", lambda *a_, **kw: digest)
    body = (await client.get(FEED, params={"min_score": 0.5})).json()
    assert {p["id"] for p in body["points"]} == {a, c} and body["scoring"] == {"mode": "classifier", "applied": True, "note": None}
    assert {p["id"]: p["sc"] for p in body["points"]} == {a: 0.9, c: 0.6}
    no_floor = (await client.get(FEED)).json()
    assert no_floor["placed"] == 3 and no_floor["scoring"]["applied"] is False


async def test_min_score_is_ignored_without_a_ranking_and_says_so(client, world, monkeypatch):
    put(1, 1)
    monkeypatch.setattr(ranking, "digest", lambda *a, **kw: {"mode": "newest", "items": []})
    body = (await client.get(FEED, params={"min_score": 0.5})).json()
    assert body["placed"] == 1 and body["scoring"]["applied"] is False and "rate" in body["scoring"]["note"]

    def boom(*a, **kw):
        raise RuntimeError("no model")
    monkeypatch.setattr(ranking, "digest", boom)
    body = (await client.get(FEED, params={"min_score": 0.5})).json()
    assert body["placed"] == 1 and body["scoring"]["mode"] == "unavailable"


async def test_feed_with_no_vectors_is_unavailable(client, world):
    body = (await client.get(FEED)).json()
    assert body["state"] == "ready" and body["candidates"] == 0 and body["points"] == []


async def test_feed_vectors_of_another_model_are_not_mixed_in(client, world):
    put(1, 1)
    vs = get_store().vectors()
    vs.begin_rebuild(ModelSpec("other/model", 8)).commit()      # a feed generation of another space
    body = (await client.get(FEED)).json()
    assert body["state"] == "unavailable" and "feed vectors" in body["reason"] and "points" not in body


# ── feed switched off ─────────────────────────────────────────────────────────

async def test_with_the_feed_off_the_overlay_route_is_404_and_no_feed_store_is_touched(client, world, monkeypatch, tmp_path):
    monkeypatch.setenv("PAPER_FEED", "false")
    touched = []
    from services.feed import store as feed_store
    monkeypatch.setattr(feed_store, "get_store", lambda: touched.append(1) or None)
    r = await client.get(FEED)
    assert r.status_code == 404 and r.json()["detail"] == "Not found"
    assert not touched and not (tmp_path / "feed").exists()
    # the query star never needs the feed
    patch_embedder(monkeypatch, topic=1)
    assert (await client.post(QUERY, json={"text": TEXT})).status_code == 200
    assert not touched


# ── visibility ────────────────────────────────────────────────────────────────

async def test_hidden_papers_never_shape_a_visible_users_overlay(client, app, world, monkeypatch):
    world.hide(1, members=("alice",))
    world.install()
    patch_embedder(monkeypatch, topic=1)
    cid = put(1, 1)

    app.state.user = "alice"
    a_feed = (await client.get(FEED)).json()
    a_query = (await client.post(QUERY, json={"text": TEXT})).json()
    assert a_feed["placed"] == 1 and near(a_feed["points"][0], 1)
    assert a_query["placed"] and near(a_query, 1) and all(n["id"].startswith("p1-") for n in a_query["neighbours"])

    app.state.user = "bob"
    b_feed = (await client.get(FEED)).json()
    b_query = (await client.post(QUERY, json={"text": TEXT})).json()
    assert b_feed["placed"] == 0 and b_feed["not_placed"] == 1 and b_feed["points"] == []        # no visible neighbour
    assert b_query["placed"] is False
    assert not any(n["id"].startswith("p1-") for n in b_query["neighbours"])
    assert "p1-" not in str(b_feed) and "p1-" not in str(b_query)
    # with no floor bob's point is pulled to the visible blobs only, never towards the hidden one
    b_open = (await client.post(QUERY, json={"text": TEXT, "min_sim": 0.0, "k": 5})).json()
    assert b_open["placed"] and not near(b_open, 1, tol=0.2)
    assert {n["id"][:2] for n in b_open["neighbours"]} <= {"p0", "p2"}
    assert cid in str(a_feed)


async def test_visibility_follows_the_user_per_request_not_the_cache(client, app, world, monkeypatch):
    world.hide(2, members=("bob",))
    world.install()
    patch_embedder(monkeypatch, topic=2)
    app.state.user = "bob"
    first = (await client.post(QUERY, json={"text": TEXT})).json()
    app.state.user = "alice"
    second = (await client.post(QUERY, json={"text": TEXT})).json()
    assert first["placed"] and not second["placed"]
    app.state.user = "bob"
    assert (await client.post(QUERY, json={"text": TEXT})).json()["placed"]


async def test_reference_stubs_are_not_neighbours(client, world, monkeypatch):
    patch_embedder(monkeypatch, topic=0)
    body = (await client.post(QUERY, json={"text": TEXT, "top": 20})).json()
    assert body["placed"] and "ref0" not in {n["id"] for n in body["neighbours"]}


# ── states ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["no layout", "other model", "other dimension", "set changed", "store stale"])
async def test_building_without_positions_when_the_layout_does_not_fit(client, world, monkeypatch, how):
    patch_embedder(monkeypatch, topic=1)
    put(1, 1)
    if how == "no layout":
        tm._cache["layout"] = None
        monkeypatch.setattr(tm, "_load_layout_file", lambda: None)
    elif how == "other model":
        world.layout.update(model="some/older-model", emb_saved_at="old")
    elif how == "other dimension":
        world.layout.update(dim=1024, emb_saved_at="old")
    elif how == "set changed":
        keep = world.layout["ids"][:10]
        world.layout.update(ids=keep, x=world.layout["x"][:10], y=world.layout["y"][:10], emb_saved_at="old")
    else:
        vectorstore.get_store("library").begin_rebuild(ModelSpec("other/model", 8)).commit()
    mx._base.update(key=None, value=None)
    for r in (await client.get(FEED), await client.post(QUERY, json={"text": TEXT})):
        body = r.json()
        assert r.status_code == 200 and body["state"] == "building" and body["reason"]
        assert not ({"points", "x", "y", "neighbours"} & set(body))


async def test_a_layout_a_little_behind_is_served_and_flagged_stale(client, world):
    put(1, 1)
    world.layout.update(emb_saved_at="an-older-write")           # same model, same dimension, same papers
    mx._base.update(key=None, value=None)
    body = (await client.get(FEED)).json()
    assert body["state"] == "ready" and body["stale"] is True and body["placed"] == 1


async def test_empty_library_index_is_unavailable(client, world):
    store = vectorstore.get_store("library")
    store.delete(store.ids())
    body = (await client.get(FEED)).json()
    assert body["state"] == "unavailable" and "points" not in body


async def test_works_with_768_dimensional_vectors(client, world, monkeypatch, tmp_path):
    from tests.map_explorer_helpers import World
    monkeypatch.setenv("EMBED_MODEL", "BAAI/bge-base-en-v1.5")                  # 768 dimensions
    vectorstore.reset()
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "v768"))
    rng = np.random.default_rng(9)
    centres = rng.normal(size=(3, 768))
    store = vectorstore.get_store("library")
    ids, vecs, xs, ys = [], [], [], []
    for t, (cx, cy) in CENTRES_2D.items():
        for i in range(12):
            v = centres[t] + 0.4 * rng.normal(size=768)
            ids.append(f"q{t}-{i}"); vecs.append(v / np.linalg.norm(v)); xs.append(cx); ys.append(cy)
    store.upsert(ids, np.vstack(vecs).astype(np.float32), [{"kind": "paper"}] * len(ids))
    m = store.manifest()
    assert m.dim == 768
    world.graph.papers = {pid: {"id": pid, "title": pid, "year": 2024, "tags": [], "project": None} for pid in ids}
    world.layout = {"ids": ids, "x": xs, "y": ys, "n": len(ids), "model": m.model, "dim": m.dim,
                    "emb_saved_at": f"{m.generation}@{m.updated_at}", "computed_at": "2026-11-20T00:00:00+00:00"}
    world.install()
    q = centres[1] + 0.4 * rng.normal(size=768)
    from services.conferences import embedder
    monkeypatch.setattr(embedder, "ready", lambda: True)
    monkeypatch.setattr(embedder, "embed_search_text", lambda text: ((q / np.linalg.norm(q)).astype(np.float32), "document"))
    body = (await client.post(QUERY, json={"text": TEXT})).json()
    assert body["state"] == "ready" and body["placed"] and near(body, 1)
    assert all(n["id"].startswith("q1-") for n in body["neighbours"])


# ── query star ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body", [
    {"text": "short"}, {"text": "   short   "}, {"text": "x" * 20001}, {"text": TEXT, "k": 0}, {"text": TEXT, "k": 21},
    {"text": TEXT, "top": 0}, {"text": TEXT, "top": 21}, {"text": TEXT, "min_sim": 2}, {"k": 5}, {},
])
async def test_query_validation_is_422(client, world, body):
    assert (await client.post(QUERY, json=body)).status_code == 422


async def test_query_returns_position_neighbours_and_mode(client, world, monkeypatch):
    calls = []
    patch_embedder(monkeypatch, topic=2, calls=calls)
    r = await client.post(QUERY, json={"text": TEXT, "k": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "ready" and body["placed"] and body["mode"] == "document" and near(body, 2)
    assert calls == [TEXT.strip()]                              # the existing embedder, once
    nb = body["neighbours"]
    assert len(nb) == 10 and [n["score"] for n in nb] == sorted((n["score"] for n in nb), reverse=True)
    assert all(n["id"].startswith("p2-") for n in nb)
    assert set(nb[0]) == {"id", "score", "x", "y", "title", "year", "status"}
    assert nb[0]["title"].startswith("Synthetic paper p2-") and nb[0]["status"] == "unread" and isinstance(nb[0]["year"], int)
    short = (await client.post(QUERY, json={"text": TEXT, "top": 3})).json()
    assert len(short["neighbours"]) == 3


async def test_a_text_far_from_the_library_is_not_placed_but_the_nearest_are_listed(client, world, monkeypatch):
    patch_embedder(monkeypatch, topic=6)
    body = (await client.post(QUERY, json={"text": TEXT})).json()
    assert body["state"] == "ready" and body["placed"] is False and "x" not in body and body["reason"]
    assert len(body["neighbours"]) == 10


async def test_query_with_the_model_still_loading_is_unavailable(client, world, monkeypatch):
    from services.conferences import embedder
    monkeypatch.setattr(embedder, "ready", lambda: False)
    monkeypatch.setattr(embedder, "remote_url", lambda: None)
    body = (await client.post(QUERY, json={"text": TEXT})).json()
    assert body["state"] == "unavailable" and "loading" in body["reason"]


async def test_query_embedding_failure_is_unavailable_and_does_not_leak_the_text(client, world, monkeypatch):
    from services.conferences import embedder
    monkeypatch.setattr(embedder, "ready", lambda: True)

    def boom(text):
        raise RuntimeError(f"cannot embed {text}")
    monkeypatch.setattr(embedder, "embed_search_text", boom)
    body = (await client.post(QUERY, json={"text": TEXT})).json()
    assert body["state"] == "unavailable" and "A title about topic one" not in str(body)


async def test_query_persists_nothing_and_never_logs_the_text(client, world, monkeypatch, tmp_path, caplog):
    patch_embedder(monkeypatch, topic=1)
    root = vectorstore.vector_dir()
    snap = lambda: sorted((str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file())
    before, n_lib, n_feed = snap(), vectorstore.get_store("library").count(), len(get_store().all_candidates())
    private = "Confidential idea about topic one: " + "details that must stay on the page " * 3
    with caplog.at_level(logging.DEBUG):
        assert (await client.post(QUERY, json={"text": private})).status_code == 200
    assert snap() == before
    assert vectorstore.get_store("library").count() == n_lib and len(get_store().all_candidates()) == n_feed
    assert "Confidential idea" not in caplog.text
    assert tm._cache["layout"] is world.layout
    assert not (tmp_path / "map").exists() or not list((tmp_path / "map").glob("*"))


async def test_query_never_embeds_a_second_model(client, world, monkeypatch):
    from services.conferences import embedder
    patch_embedder(monkeypatch, topic=1)
    loads = []
    monkeypatch.setattr(embedder, "_get_model", lambda *a, **k: loads.append(1), raising=False)
    await client.post(QUERY, json={"text": TEXT})
    assert not loads


# ── config sanity ─────────────────────────────────────────────────────────────

def test_feed_flag_is_the_only_switch(monkeypatch):
    monkeypatch.delenv("PAPER_FEED", raising=False)
    assert config.enabled() is False
