"""The default similarity floor of the overlays is derived from the library's own vectors."""
from __future__ import annotations

import numpy as np

from services import map_explorer as mx


def unit(rng, n, dim, tilt=0.0):
    v = rng.normal(size=(n, dim)).astype(np.float32)
    v[:, 0] += tilt
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def test_floor_is_the_99th_percentile_of_random_pair_similarity(monkeypatch):
    monkeypatch.delenv("MAP_OVERLAY_MIN_SIM", raising=False)
    mx._floor_cache.clear()
    X = unit(np.random.default_rng(0), 400, 64)
    S = X @ X.T
    expected = np.percentile(S[~np.eye(len(X), dtype=bool)], 99)
    assert abs(mx.default_floor(X) - expected) < 0.01


def test_floor_follows_the_model_not_a_fixed_number(monkeypatch):
    """Vectors of a model whose unrelated papers are already similar get a higher floor."""
    monkeypatch.delenv("MAP_OVERLAY_MIN_SIM", raising=False)
    mx._floor_cache.clear()
    rng = np.random.default_rng(1)
    spread, tight = unit(rng, 400, 64), unit(rng, 400, 64, tilt=8.0)
    assert mx.default_floor(tight) > mx.default_floor(spread) + 0.2


def test_environment_override_wins_and_bad_values_are_ignored(monkeypatch):
    mx._floor_cache.clear()
    X = unit(np.random.default_rng(2), 100, 16)
    monkeypatch.setenv("MAP_OVERLAY_MIN_SIM", "0.4")
    assert mx.default_floor(X) == 0.4
    monkeypatch.setenv("MAP_OVERLAY_MIN_SIM", "banana")
    mx._floor_cache.clear()
    assert 0.0 <= mx.default_floor(X) <= 1.0


def test_a_tiny_library_gets_no_floor_and_the_result_is_cached(monkeypatch):
    monkeypatch.delenv("MAP_OVERLAY_MIN_SIM", raising=False)
    mx._floor_cache.clear()
    assert mx.default_floor(unit(np.random.default_rng(3), 10, 8)) == 0.0
    X = unit(np.random.default_rng(4), 200, 16)
    a = mx.default_floor(X)
    assert mx.default_floor(X) == a and len(mx._floor_cache) == 1
