"""k-nearest-neighbour projection of new points onto the library layout (pure numpy)."""
from __future__ import annotations

import numpy as np
import pytest

from services import map_explorer as mx
from tests.feed_helpers import topic_vec
from tests.map_explorer_helpers import CENTRES_2D


def library(n_per=15, dim=384):
    rng = np.random.default_rng(1)
    X, xy, topic = [], [], []
    for t, (cx, cy) in CENTRES_2D.items():
        for i in range(n_per):
            X.append(topic_vec(t, f"{t}-{i}"))
            xy.append((cx + rng.normal(scale=0.02), cy + rng.normal(scale=0.02)))
            topic.append(t)
    return np.vstack(X), np.array(xy), np.array(topic)


def test_a_point_lands_near_the_mean_of_its_neighbours():
    X, xy, topic = library()
    allowed = np.ones(len(X), bool)
    for t, (cx, cy) in CENTRES_2D.items():
        q = topic_vec(t, "new point")
        pr = mx.project_points(q[None, :], X, xy, allowed, k=5, min_sim=0.5)
        assert pr.placed[0]
        assert np.linalg.norm(pr.xy[0] - np.array([cx, cy])) < 0.05
        assert set(topic[pr.top_idx[0, :5]]) == {t}


def test_position_is_the_similarity_weighted_mean():
    X = np.eye(4, dtype=np.float32)                      # four orthogonal library vectors
    xy = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    q = np.array([0.8, 0.6, 0.0, 0.0], dtype=np.float32)  # similarities 0.8, 0.6, 0, 0
    pr = mx.project_points(q, X, xy, np.ones(4, bool), k=2, min_sim=0.1)
    expected = (0.8 * xy[0] + 0.6 * xy[1]) / 1.4
    assert np.allclose(pr.xy[0], expected)
    assert np.allclose(pr.top_sim[0, :2], [0.8, 0.6])


def test_neighbours_below_the_floor_do_not_count_and_a_point_without_any_is_not_placed():
    X = np.eye(4, dtype=np.float32)
    xy = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    q = np.array([0.8, 0.6, 0.0, 0.0], dtype=np.float32)
    pr = mx.project_points(q, X, xy, np.ones(4, bool), k=4, min_sim=0.7)        # only the first reaches 0.7
    assert pr.placed[0] and np.allclose(pr.xy[0], xy[0])
    batch = np.vstack([q, np.eye(4, dtype=np.float32)[3], np.eye(4, dtype=np.float32)[2]])   # 0.8 < 0.95; two exact hits
    pr = mx.project_points(batch, X, xy, np.ones(4, bool), k=1, min_sim=0.95)
    assert pr.placed.tolist() == [False, True, True]
    assert np.allclose(pr.xy[~pr.placed], 0.0)


def test_unplaced_candidates_are_counted_by_feed_floor_not_by_chance():
    X, xy, _ = library()
    allowed = np.ones(len(X), bool)
    batch = np.vstack([topic_vec(1, "a"), topic_vec(5, "unrelated"), topic_vec(2, "b"), topic_vec(6, "other")])
    pr = mx.project_points(batch, X, xy, allowed, k=5, min_sim=0.62)
    assert pr.placed.tolist() == [True, False, True, False]


def test_disallowed_papers_are_never_neighbours():
    X, xy, topic = library()
    allowed = topic != 1
    q = topic_vec(1, "query about topic one")
    pr = mx.project_points(q, X, xy, allowed, k=5, min_sim=0.0, keep=10)
    assert not (set(topic[pr.top_idx[0][pr.top_idx[0] >= 0]]) & {1})
    assert np.linalg.norm(pr.xy[0] - np.array(CENTRES_2D[1])) > 0.3          # not drawn towards the hidden blob
    nothing = mx.project_points(q, X, xy, np.zeros(len(X), bool), k=5, min_sim=0.0)
    assert not nothing.placed[0] and (nothing.top_idx == -1).all()


def test_chunking_gives_the_same_result():
    X, xy, _ = library()
    rng = np.random.default_rng(0)
    Q = np.vstack([topic_vec(int(t), f"q{i}") for i, t in enumerate(rng.integers(0, 3, 23))])
    allowed = np.ones(len(X), bool)
    a = mx.project_points(Q, X, xy, allowed, k=4, min_sim=0.3, keep=6, chunk=5)
    b = mx.project_points(Q, X, xy, allowed, k=4, min_sim=0.3, keep=6, chunk=1000)
    assert np.allclose(a.xy, b.xy) and (a.top_idx == b.top_idx).all() and (a.placed == b.placed).all()


def test_empty_inputs_and_fewer_papers_than_k():
    X, xy, _ = library(n_per=2)
    assert mx.project_points(np.zeros((0, 384), np.float32), X, xy, np.ones(len(X), bool)).xy.shape == (0, 2)
    few = np.zeros(len(X), bool)
    few[:2] = True
    pr = mx.project_points(topic_vec(0, "q"), X, xy, few, k=5, min_sim=0.0, keep=8)
    assert pr.top_idx.shape == (1, 8) and (pr.top_idx[0, 2:] == -1).all() and pr.placed[0]


@pytest.mark.parametrize("dim", [384, 768, 1024])
def test_any_dimension_works(dim):
    rng = np.random.default_rng(5)
    centres = rng.normal(size=(3, dim))
    X = np.vstack([c + 0.3 * rng.normal(size=(10, dim)) for c in centres]).astype(np.float32)
    X /= np.linalg.norm(X, axis=1, keepdims=True)
    xy = np.repeat(np.array([[0.1, 0.1], [0.9, 0.1], [0.5, 0.9]]), 10, axis=0)
    q = (centres[2] + 0.3 * rng.normal(size=dim)).astype(np.float32)
    q /= np.linalg.norm(q)
    pr = mx.project_points(q, X, xy, np.ones(30, bool), k=5, min_sim=0.3)
    assert pr.placed[0] and np.allclose(pr.xy[0], [0.5, 0.9], atol=1e-6)
