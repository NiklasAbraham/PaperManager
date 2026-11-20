"""The topic map reads its vectors from the vector store (any model and dimension), with the old export files as fallback."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pytest

from services import topic_map as tm
from services import vectorstore
from services.vectorstore.model_config import ModelSpec


def fill(n=30, dim=None, seed=0):
    rng = np.random.default_rng(seed)
    store = vectorstore.get_store("library")
    d = dim or store.manifest().dim
    X = rng.normal(size=(n, d)).astype(np.float32)
    X /= np.linalg.norm(X, axis=1, keepdims=True)
    ids = [f"s{i}" for i in range(n)]
    store.upsert(ids, X, [{"kind": "paper"}] * n)
    return store, ids, X


def write_files(edir, ids, X, model="old/model", saved="legacy-1"):
    np.save(edir / "emb.npy", X)
    (edir / "meta.json").write_text(json.dumps({"saved_at": saved, "ids": ids, "model": model, "dim": int(X.shape[1])}))


@pytest.fixture
def edir(tmp_path, monkeypatch):
    d = tmp_path / "emb"
    d.mkdir()
    monkeypatch.setenv("TOPIC_MAP_DIR", str(tmp_path / "map"))
    monkeypatch.setattr(tm, "emb_dir", lambda: d)
    monkeypatch.setitem(tm._cache, "meta_mtime", None)
    monkeypatch.setitem(tm._cache, "meta", None)
    monkeypatch.setitem(tm._cache, "layout", None)
    return d


def test_meta_comes_from_the_store_without_any_export_file(edir):
    store, ids, _ = fill()
    meta = tm._read_meta(edir)
    m = store.manifest()
    assert meta == {"saved_at": f"{m.generation}@{m.updated_at}", "n": 30, "model": m.model, "dim": m.dim, "source": "store"}
    store.upsert(["extra"], np.ones((1, m.dim), np.float32) / np.sqrt(m.dim))
    again = tm._read_meta(edir)
    assert again["n"] == 31                                                      # the count moves with every add or delete


def test_files_are_the_fallback_when_the_store_is_missing_empty_or_stale(edir):
    X = np.eye(4, dtype=np.float32)
    write_files(edir, ["a", "b", "c", "d"], X)
    assert tm._read_meta(edir)["source"] == "file"                               # no store yet
    store = vectorstore.get_store("library")
    assert tm._read_meta(edir)["source"] == "file"                               # empty store
    fill()
    assert tm._read_meta(edir)["source"] == "store"
    store.begin_rebuild(ModelSpec("some/other-model", 8)).commit()                # another space: stale
    meta = tm._read_meta(edir)
    assert meta["source"] == "file" and meta["n"] == 4 and meta["model"] == "old/model"


def test_no_store_and_no_files_means_no_meta(edir):
    assert tm._read_meta(edir) is None


def test_layout_is_built_from_the_store_and_records_model_and_dimension(edir):
    store, ids, X = fill(n=40)
    layout = tm.build_layout_file(edir)
    m = store.manifest()
    assert sorted(layout["ids"]) == sorted(ids) and layout["n"] == 40
    assert layout["model"] == m.model and layout["dim"] == m.dim == X.shape[1]
    assert layout["emb_saved_at"] == f"{m.generation}@{m.updated_at}"
    assert not (tm._is_stale(layout, tm._read_meta(edir)))
    assert json.loads((tm.map_dir() / "layout.json").read_text())["dim"] == m.dim


def test_layout_adapts_to_a_768_dimensional_library(edir, monkeypatch):
    monkeypatch.setenv("EMBED_MODEL", "BAAI/bge-base-en-v1.5")
    vectorstore.reset()
    store, ids, X = fill(n=40, seed=2)
    assert store.manifest().dim == 768
    layout = tm.build_layout_file(edir)
    assert layout["dim"] == 768 and len(layout["x"]) == 40 and all(0 <= v <= 1 for v in layout["x"])


def test_layout_falls_back_to_the_files_and_records_what_it_used(edir):
    rng = np.random.default_rng(1)
    X = rng.normal(size=(25, 16)).astype(np.float32)
    X /= np.linalg.norm(X, axis=1, keepdims=True)
    ids = [f"f{i}" for i in range(25)]
    write_files(edir, ids, X, model="legacy/model", saved="t9")
    layout = tm.build_layout_file(edir)
    assert layout["ids"] == ids and layout["emb_saved_at"] == "t9" and layout["model"] == "legacy/model" and layout["dim"] == 16


def test_a_new_model_or_dimension_marks_the_layout_stale_and_rebuilds_at_once(edir, monkeypatch):
    lay = {"emb_saved_at": "g1@t", "n": 100, "model": "model-a", "dim": 384,
           "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    same = {"saved_at": "g1@t", "n": 100, "model": "model-a", "dim": 384}
    assert not tm._is_stale(lay, same) and not tm._space_changed(lay, same)
    monkeypatch.setenv("TOPIC_MAP_MIN_INTERVAL", "99999")                        # a fresh layout would otherwise be kept
    newer = {**same, "saved_at": "g1@t2"}
    assert tm._is_stale(lay, newer) and not tm._needs_layout(lay, newer)         # same model: the interval protects it
    other_model = {**newer, "model": "model-b"}
    assert tm._space_changed(lay, other_model) and tm._needs_layout(lay, other_model)
    other_dim = {**newer, "dim": 768}
    assert tm._space_changed(lay, other_dim) and tm._needs_layout(lay, other_dim)
    assert tm._is_stale(lay, {**same, "model": "model-b"})                       # even with an equal fingerprint
    assert not tm._space_changed({"emb_saved_at": "x", "n": 1}, other_model)     # a layout without a recorded model is not judged


def test_a_layout_from_before_models_were_recorded_is_rebuilt_once_it_is_stale(monkeypatch):
    monkeypatch.setenv("TOPIC_MAP_MIN_INTERVAL", "99999")
    legacy = {"emb_saved_at": "t1", "n": 100, "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    assert not tm._needs_layout(legacy, {"saved_at": "t1", "n": 100, "model": "model-a", "dim": 384})       # current: left alone
    assert tm._needs_layout(legacy, {"saved_at": "g1@t", "n": 100, "model": "model-a", "dim": 384})         # stale: rebuilt at once
    assert not tm._needs_layout(legacy, {"saved_at": "t2", "n": 100})                                       # meta without a model: as before


def test_current_layout_loads_the_file_once(edir):
    assert tm.current_layout() is None
    (tm.map_dir()).mkdir(parents=True, exist_ok=True)
    (tm.map_dir() / "layout.json").write_text(json.dumps({"ids": ["a"], "x": [0.1], "y": [0.2], "n": 1}))
    first = tm.current_layout()
    assert first["ids"] == ["a"] and tm.current_layout() is first
