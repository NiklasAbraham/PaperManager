"""Private collections: snippet texts on disk, thresholds from the stored feed, hits, /feed?collection=.
Synthetic data and a temporary folder, no network, no database. Nothing here names a real collection."""
from __future__ import annotations

import numpy as np
import pytest

from services.conferences import embedder
from services.feed import collections, ranking
from tests.feed_helpers import fake_embed
from tests.test_feed_router import app, choose, client, lib, put, st  # noqa: F401 — fixtures


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A collection of four texts: three variants of topic 1 and one of topic 2; members must hit three."""
    root = tmp_path / "collections"
    d = root / "demo"
    d.mkdir(parents=True)
    for i, (t, tag) in enumerate([("one a", 1), ("one b", 1), ("one c", 1), ("two", 2)]):
        (d / f"{i:03d}_{t.replace(' ', '_')}.txt").write_text(f"Snippet {t}\ntopic-{tag} body {t}\n")
    (d / "collection.json").write_text('{"name": "Demo topics", "quantile": 0.8}')
    monkeypatch.setenv("COLLECTIONS_DIR", str(root))
    monkeypatch.setattr(embedder, "embed", fake_embed)
    collections.forget()
    yield d
    collections.forget()


def fill(st, n=240):
    """A feed of ``n`` papers spread over eight topics, plus the ids by topic."""
    ids = {t: [] for t in range(8)}
    for i in range(n):
        ids[i % 8].append(put(st, i, i % 8))
    return ids


# ── the folder and the numpy core ─────────────────────────────────────────────

def test_available_lists_folders_with_enough_texts(folder, tmp_path):
    assert collections.available() == [{"slug": "demo", "name": "Demo topics", "snippets": 4}]
    thin = tmp_path / "collections" / "thin"
    thin.mkdir()
    (thin / "a.txt").write_text("only one")
    assert [c["slug"] for c in collections.available()] == ["demo"]


def test_unknown_or_malformed_slug_is_refused(folder):
    for bad in ("nope", "../demo", "", "a/b"):
        with pytest.raises(collections.UnknownCollection):
            collections.get(bad, store=None)


def test_a_feed_too_small_to_calibrate_says_so(folder, st):
    put(st, 1, 1)
    with pytest.raises(collections.CollectionUnavailable, match="at least"):
        collections.get("demo", st)


def test_hits_members_and_order(folder, st):
    ids = fill(st)
    col = collections.get("demo", st)
    assert col.k == 4 and col.needed() == 3 and col.quantile == 0.8
    vecs = st.get_embeddings(ids[1] + ids[2] + ids[5])
    X = np.vstack([vecs[i] for i in ids[1] + ids[2] + ids[5]])
    rd = collections.read(X, col)
    n1, n2 = len(ids[1]), len(ids[2])
    assert (rd.hits[:n1] >= 3).all() and rd.member()[:n1].all()                 # topic 1: the three variants
    assert (rd.hits[n1:n1 + n2] == 1).all() and not rd.member()[n1:n1 + n2].any()   # topic 2: one snippet only
    assert not rd.member()[n1 + n2:].any() and rd.hits[n1 + n2:].max() <= 1
    row = rd.at(0)
    assert row["member"] and row["of"] == 4 and row["nearest"].startswith("Snippet one")


def test_separation_reports_the_nearest_other_snippet(folder, st):
    fill(st)
    s = collections.separation(collections.get("demo", st))
    assert s["snippets"] == 4 and s["max_nearest_other"] >= s["mean_nearest_other"]


def test_vectors_are_cached_next_to_the_texts_and_rebuilt_when_a_text_changes(folder, st, monkeypatch):
    fill(st)
    collections.get("demo", st)
    cached = list(folder.glob(".vectors-*.npz"))
    assert len(cached) == 1
    collections.forget()
    monkeypatch.setattr(embedder, "embed", lambda *a, **k: pytest.fail("must come from the cache"))
    collections.get("demo", st)
    monkeypatch.setattr(embedder, "embed", fake_embed)
    (folder / "003_two.txt").write_text("Snippet two\ntopic-3 changed\n")
    collections.forget()
    collections.get("demo", st)
    now = list(folder.glob(".vectors-*.npz"))
    assert len(now) == 1 and now != cached


# ── /feed ─────────────────────────────────────────────────────────────────────

async def test_feed_filters_to_members_and_ranks_by_hits(folder, client, st):
    await choose(client)
    ids = fill(st)
    d = (await client.get("/feed?collection=demo&limit=100")).json()
    assert d["sort"] == "collection" and d["collection"] == "demo"
    got = {i["id"] for i in d["items"]}
    assert set(ids[1]) <= got and not got & (set(ids[2]) | set(ids[5])) and d["total"] == len(got) < 120
    assert all(i["collections"][0]["member"] and i["collections"][0]["hits"] >= 3 for i in d["items"])
    assert d["collections"][0]["slug"] == "demo" and d["collections"][0]["needed"] == 3
    hits = [i["collections"][0]["hits"] for i in d["items"]]
    assert hits == sorted(hits, reverse=True)


async def test_members_only_false_ranks_everybody(folder, client, st):
    await choose(client)
    ids = fill(st)
    d = (await client.get("/feed?collection=demo&members_only=false&limit=100")).json()
    assert d["total"] == sum(len(v) for v in ids.values())
    top = [i for i in d["items"] if i["collections"][0]["member"]]
    assert set(ids[1]) <= {i["id"] for i in top} and d["items"][0]["collections"][0]["member"]


async def test_plain_feed_carries_the_collection_reading_and_choices(folder, client, st):
    await choose(client)
    fill(st)
    d = (await client.get("/feed?limit=100")).json()
    assert [c["slug"] for c in d["collections"]] == ["demo"] and d["collection"] is None
    by = {i["id"]: i["collections"][0] for i in d["items"]}
    assert any(c["member"] for c in by.values()) and any(not c["member"] for c in by.values())


async def test_collection_overrides_the_users_minimum_score(folder, client, st):
    await choose(client, min_score=0.99)
    ids = fill(st)
    d = (await client.get("/feed?collection=demo&limit=100")).json()
    got = {i["id"] for i in d["items"]}
    assert set(ids[1]) <= got and not got & set(ids[2])


async def test_unknown_collection_is_404_and_a_tiny_feed_is_409(folder, client, st):
    await choose(client)
    put(st, 1, 1)
    assert (await client.get("/feed?collection=nope")).status_code == 404
    assert (await client.get("/feed?collection=demo")).status_code == 409


async def test_a_broken_collection_never_breaks_the_plain_feed(folder, client, st, monkeypatch):
    await choose(client)
    put(st, 1, 1)                                  # too few papers to calibrate: skipped, the digest still ranks
    d = (await client.get("/feed")).json()
    assert d["total"] == 1 and d["items"][0]["collections"] == []


def test_no_collection_text_is_part_of_the_repository():
    """The texts live in an ignored folder; the repository only ignores it."""
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["git", "check-ignore", "backend/collections/x/001_a.txt"], cwd=root, capture_output=True, text=True)
    assert out.returncode == 0, "backend/collections/ must be in .gitignore"
