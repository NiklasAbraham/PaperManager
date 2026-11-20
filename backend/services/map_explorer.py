"""Overlays for the topic map explorer: feed candidates and pasted ideas placed on the library's map.

The map's layout (services.topic_map) is a UMAP-style embedding of the library. UMAP cannot place a new
point without refitting, so an overlay point is placed at the similarity-weighted mean map position of its
``k`` nearest library papers (k-nearest-neighbour projection), counting only neighbours whose cosine
similarity reaches a floor. A point with no such neighbour is left off the map and counted. This is an
approximation: an overlay point lands where its neighbours are, not where a refit would put it.

* The vectors come from the library namespace of the vector store (services.vectorstore), whatever their
  model and dimension; the layout's cached per-paper positions come from services.topic_map.
* Only papers the requesting user may see (and that are library papers, not reference stubs) are neighbour
  candidates, so a hidden paper never influences a position, a neighbour list or a count.
* The work is one matrix product per chunk of overlay points against the visible library vectors, on the
  request path; nothing is stored and nothing runs in the background.
* While the layout is being built, or was made from other vectors than the current ones (another model or
  dimension, or a very different set of papers), the answer is ``state: "building"`` without positions.

Spec: .specs/017_dashboard.md ("Map explorer").
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import numpy as np

from services import topic_map
from services.topic_map import SYSTEM_TAG

log = logging.getLogger(__name__)

K_DEFAULT, K_MAX = 5, 20
TOP_DEFAULT, TOP_MAX = 10, 20
DAYS_DEFAULT, DAYS_MAX = 7, 30
MAX_CANDIDATES = 5000        # newest first; the rest is reported as ``truncated``
CHUNK = 512                  # overlay points per matrix product
MIN_OVERLAP = 0.9            # share of layout papers (and of store papers) both sides must have in common
WEIGHT_FLOOR = 1e-6
FLOOR_SAMPLE = 1000          # library vectors sampled to find the model's "unrelated" similarity level
FLOOR_PERCENTILE = 99.0      # a neighbour must beat this share of random pairs to count
_floor_cache: dict[tuple, float] = {}


def default_floor(X: np.ndarray) -> float:
    """Cosine floor for a neighbour, derived from the vectors themselves so it suits any embedding model.

    ``MAP_OVERLAY_MIN_SIM`` overrides it. Otherwise it is the 99th percentile of the similarity between
    random pairs of library papers: a neighbour that does not beat 99 % of unrelated pairs is not a
    neighbour. (A fixed number would not do: the similarity of related and unrelated papers differs a lot
    between models.)"""
    import os
    env = os.environ.get("MAP_OVERLAY_MIN_SIM", "").strip()
    if env:
        try:
            return min(1.0, max(0.0, float(env)))
        except ValueError:
            pass
    key = (id(X), X.shape)
    hit = _floor_cache.get(key)
    if hit is not None:
        return hit
    n = X.shape[0]
    if n < 20:
        return 0.0
    rng = np.random.default_rng(0)
    idx = rng.choice(n, size=min(n, FLOOR_SAMPLE), replace=False)
    S = X[idx] @ X[idx].T
    off = S[~np.eye(len(idx), dtype=bool)]
    val = round(float(np.percentile(off, FLOOR_PERCENTILE)), 3)
    if len(_floor_cache) > 4:
        _floor_cache.clear()
    _floor_cache[key] = val
    return val


class Projection(NamedTuple):
    xy: np.ndarray        # (m, 2) map position, zeros where not placed
    placed: np.ndarray    # (m,) bool
    top_idx: np.ndarray   # (m, keep) row indices of the nearest allowed neighbours, best first, -1 padded
    top_sim: np.ndarray   # (m, keep) their cosine similarity, -1 padded


def project_points(Q: np.ndarray, X: np.ndarray, xy: np.ndarray, allowed: np.ndarray, k: int = K_DEFAULT,
                   min_sim: float = 0.0, keep: int = 0, chunk: int = CHUNK) -> Projection:
    """k-nearest-neighbour projection of unit vectors ``Q`` (m, d) onto a layout.

    ``X`` (n, d) are the unit vectors of the layout's papers and ``xy`` (n, 2) their map positions;
    ``allowed`` (n,) marks the papers that may be neighbours. Each point goes to the similarity-weighted
    mean position of its ``k`` most similar allowed papers whose similarity is at least ``min_sim``; one
    without such a neighbour is not placed. ``keep`` (>= k) additionally returns that many nearest papers
    with their similarity (the position still uses the first ``k``)."""
    Q = np.asarray(Q, dtype=np.float32)
    if Q.ndim == 1:
        Q = Q[None, :]
    X = np.asarray(X, dtype=np.float32)
    allowed = np.asarray(allowed, dtype=bool)
    m, n = Q.shape[0], X.shape[0]
    keep = max(int(keep), int(k))
    n_allowed = int(np.count_nonzero(allowed))
    kk = min(keep, n_allowed)
    out = np.zeros((m, 2))
    placed = np.zeros(m, dtype=bool)
    top_idx = np.full((m, keep), -1, dtype=np.int64)
    top_sim = np.full((m, keep), -1.0, dtype=np.float32)
    if m == 0 or n == 0 or kk == 0:
        return Projection(out, placed, top_idx, top_sim)
    mask_out = None if n_allowed == n else ~allowed
    xy = np.asarray(xy, dtype=np.float64)
    use = min(k, kk)
    for s in range(0, m, chunk):
        e = min(m, s + chunk)
        S = Q[s:e] @ X.T
        if mask_out is not None:
            S[:, mask_out] = -np.inf
        part = np.argpartition(-S, kk - 1, axis=1)[:, :kk]
        sims = np.take_along_axis(S, part, axis=1)
        order = np.argsort(-sims, axis=1, kind="stable")
        part = np.take_along_axis(part, order, axis=1)
        sims = np.take_along_axis(sims, order, axis=1)
        top_idx[s:e, :kk] = part
        top_sim[s:e, :kk] = sims
        w = np.where(sims[:, :use] >= min_sim, np.maximum(sims[:, :use], WEIGHT_FLOOR), 0.0).astype(np.float64)
        tot = w.sum(axis=1)
        ok = tot > 0
        pos = (xy[part[:, :use]] * w[:, :, None]).sum(axis=1) / np.where(ok, tot, 1.0)[:, None]
        out[s:e] = np.where(ok[:, None], pos, 0.0)
        placed[s:e] = ok
    return Projection(out, placed, top_idx, top_sim)


# --------------------------------------------------------------------------- context (layout + vectors)


@dataclass
class Context:
    ids: list[str]
    X: np.ndarray            # (n, d) library vectors of the papers that are on the layout
    xy: np.ndarray           # (n, 2)
    lib: np.ndarray          # (n,) bool: library paper (not a reference stub) known to the attribute cache
    info: list[dict | None]  # per row: {"title", "year", "status"} for library papers
    stale: bool


_lock = threading.Lock()
_base: dict = {"key": None, "value": None}     # layout x store: (ids, X, xy) or a reason string
_attrs: dict = {"key": None, "lib": None, "info": None}


def _not_ready(state: str, reason: str) -> dict:
    return {"state": state, "reason": reason}


def _library_store():
    from services.library_search import semantic
    return semantic.peek()


def _incompatible(layout: dict, fingerprint: str, model: str, ids_store: list[str], dim: int) -> str | None:
    """None when the layout fits the store's vectors, else why not: another dimension or model, or a
    set of papers that differs a lot."""
    if layout.get("dim") and int(layout["dim"]) != int(dim):
        return "the map was made from vectors of another dimension and is being rebuilt"
    exact = layout.get("emb_saved_at") == fingerprint
    if exact:
        return None
    if not layout.get("model") or layout.get("model") != model:
        return "the map is being rebuilt for the current embedding model"
    common = len(set(layout["ids"]) & set(ids_store))
    if common < MIN_OVERLAP * max(1, len(layout["ids"])) or common < MIN_OVERLAP * max(1, len(ids_store)):
        return "the library changed a lot since the map was made; it is being rebuilt"
    return None


def _base_context(layout: dict, store) -> tuple[tuple | None, str | None, tuple | None]:
    """((ids, X, xy), reason, key): the layout's papers that have a vector, in store order; cached per
    (layout, store generation and update)."""
    m = store.manifest()
    if m is None:
        return None, "the library index has not been built yet", None
    fp = f"{m.generation}@{m.updated_at}"
    key = (layout.get("computed_at"), layout.get("emb_saved_at"), fp, store.count())
    with _lock:
        if _base["key"] == key:
            v = _base["value"]
            return (v, None, key) if isinstance(v, tuple) else (None, v, key)
    ids_s, M = store.all_vectors()
    why = _incompatible(layout, fp, m.model, list(ids_s), int(M.shape[1]) if M.ndim == 2 else 0)
    value: tuple | str
    if why is None:
        pos = {pid: (x, y) for pid, x, y in zip(layout["ids"], layout["x"], layout["y"])}
        rows = [i for i, pid in enumerate(ids_s) if pid in pos]
        ids = [ids_s[i] for i in rows]
        value = (ids, np.ascontiguousarray(M[rows], dtype=np.float32),
                 np.array([pos[pid] for pid in ids], dtype=np.float64).reshape(-1, 2))
    else:
        value = why
    with _lock:
        _base["key"], _base["value"] = key, value
    return (value, None, key) if isinstance(value, tuple) else (None, value, key)


def _attr_part(ids: list[str], attrs: dict, base_key: tuple) -> tuple[np.ndarray, list[dict | None]]:
    """Per row: is it a library paper (not a stub), and its title / year / status; cached per (rows, attributes)."""
    key = (base_key, topic_map._cache.get("attrs_hash"))
    with _lock:
        if _attrs["key"] == key:
            return _attrs["lib"], _attrs["info"]
    by_id = {p["id"]: p for p in attrs["papers"]}
    lib = np.zeros(len(ids), dtype=bool)
    info: list[dict | None] = [None] * len(ids)
    for i, pid in enumerate(ids):
        rec = by_id.get(pid)
        if rec is None or SYSTEM_TAG in (rec.get("tags") or []):
            continue
        lib[i] = True
        info[i] = {"title": (rec.get("title") or "")[:140], "year": topic_map._year_of(rec),
                   "status": topic_map._status_of(rec)}
    with _lock:
        _attrs["key"], _attrs["lib"], _attrs["info"] = key, lib, info
    return lib, info


def get_context(driver) -> tuple[Context | None, dict | None]:
    """(context, None) when overlays can be placed, else (None, {"state", "reason"}). ``state`` is
    ``building`` while the layout is missing, being rebuilt or made from other vectors than the
    current ones, and ``unavailable`` when there is no usable library index."""
    store = _library_store()
    if store is None:
        return None, _not_ready("unavailable", "the library index has not been built yet")
    try:
        if store.is_stale():
            return None, _not_ready("building", "the embedding model was changed and the library index is being rebuilt")
        if store.count() == 0:
            return None, _not_ready("unavailable", "the library index is still being built")
    except Exception:  # noqa: BLE001
        return None, _not_ready("unavailable", "the library index could not be read")
    layout = topic_map.current_layout()
    if layout is None or not layout.get("ids"):
        return None, _not_ready("building", "the map has not been computed yet")
    try:
        base, why, key = _base_context(layout, store)
    except Exception:  # noqa: BLE001 — a store swapped for a rebuild while reading
        log.warning("map explorer: the library vectors could not be read", exc_info=True)
        return None, _not_ready("building", "the library index is being rebuilt")
    if base is None:
        return None, _not_ready("building", why or "the map is being rebuilt")
    attrs = topic_map._get_attrs(driver)
    if attrs is None:
        return None, _not_ready("building", "the library attributes are still loading")
    ids, X, xy = base
    lib, info = _attr_part(ids, attrs, key)
    meta = topic_map.library_meta()
    stale = bool(meta is not None and topic_map._is_stale(layout, meta))
    return Context(ids=ids, X=X, xy=xy, lib=lib, info=info, stale=stale), None


def allowed_mask(ctx: Context, driver) -> np.ndarray:
    """Rows a neighbour may come from for the requesting user: library papers the user may see."""
    hidden, _ = topic_map.hidden_paper_ids(driver)
    if not hidden:
        return ctx.lib
    vis = np.fromiter((pid not in hidden for pid in ctx.ids), dtype=bool, count=len(ctx.ids))
    return ctx.lib & vis


def _r4(v: float) -> float:
    return round(float(v), 4)


# --------------------------------------------------------------------------- query star


def place_query(driver, vector: np.ndarray, k: int = K_DEFAULT, min_sim: float | None = None, top: int = TOP_DEFAULT) -> dict:
    """Position and nearest library papers of one embedded text; ``vector`` is a unit vector of the
    library's model. Returns the body of POST /stats/topic-map/overlay/query (without ``mode``)."""
    ctx, why = get_context(driver)
    if ctx is None:
        return why
    if int(np.shape(vector)[-1]) != int(ctx.X.shape[1]):
        return _not_ready("unavailable", "the embedding model does not match the library index")
    allowed = allowed_mask(ctx, driver)
    if min_sim is None:
        min_sim = default_floor(ctx.X)
    pr = project_points(vector, ctx.X, ctx.xy, allowed, k=k, min_sim=min_sim, keep=top)
    neigh = []
    for j, s in zip(pr.top_idx[0, :top], pr.top_sim[0, :top]):
        if j < 0:
            break
        rec = ctx.info[j] or {}
        neigh.append({"id": ctx.ids[j], "score": _r4(s), "x": _r4(ctx.xy[j, 0]), "y": _r4(ctx.xy[j, 1]),
                      "title": rec.get("title", ""), "year": rec.get("year"), "status": rec.get("status", "unread")})
    placed = bool(pr.placed[0])
    out = {"state": "ready", "stale": ctx.stale, "placed": placed, "k": k, "min_sim": min_sim, "neighbours": neigh}
    if placed:
        out.update(x=_r4(pr.xy[0, 0]), y=_r4(pr.xy[0, 1]))
    else:
        out["reason"] = "no library paper is similar enough" if neigh else "there are no library papers to compare with"
    return out


# --------------------------------------------------------------------------- feed layer


def _digest_scores(driver, store, user: str, days: int) -> tuple[dict[str, float], str, str | None]:
    """({candidate id: score}, mode, note) from the user's ranked digest; no scores in ``newest`` mode."""
    from services.feed import ranking

    try:
        d = ranking.digest(driver, store, user, days=days, skip=0, limit=10 ** 6, include_rated=True,
                           with_neighbours=False)
    except Exception:  # noqa: BLE001 — the layer works without scores
        log.warning("map explorer: the feed digest could not be scored", exc_info=True)
        return {}, "unavailable", "the feed ranking could not be computed"
    if d["mode"] == "newest":
        return {}, "newest", "No ranking yet: rate a few papers in the feed first."
    return {it["id"]: it["score"] for it in d["items"] if it.get("score") is not None}, d["mode"], None


def feed_overlay(driver, user: str, days: int = DAYS_DEFAULT, k: int = K_DEFAULT, min_sim: float | None = None,
                 min_score: float = 0.0, now: datetime | None = None) -> dict:
    """Stored feed candidates of the last ``days`` days at their projected map positions (see module doc).
    Candidates the user dismissed or disliked are left out. The caller has checked that the feed is on."""
    from services import similar_search as ss
    from services.feed import library as feed_library
    from services.feed.store import get_store
    from services.vectorstore import StaleStoreError

    ctx, why = get_context(driver)
    if ctx is None:
        return {**why, "days": days}
    store = get_store()
    try:
        vs = store.vectors()
        if vs.is_stale():
            raise StaleStoreError("stale")
        since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).date().isoformat()
        ids, M = vs.all_vectors({"published": {"gte": since}})
    except StaleStoreError:
        return {**_not_ready("unavailable", "the embedding model was changed and the feed vectors are being rebuilt"),
                "days": days}
    except Exception:  # noqa: BLE001
        log.warning("map explorer: the feed vectors could not be read", exc_info=True)
        return {**_not_ready("unavailable", "the feed could not be opened"), "days": days}
    if len(ids) and int(M.shape[1]) != int(ctx.X.shape[1]):
        return {**_not_ready("unavailable", "the feed vectors are of another embedding model"), "days": days}
    cands = store.by_ids(list(ids))
    dismissed = {cid for cid, (v, _) in store.labels(user).items() if v <= 0}
    rows = [i for i, cid in enumerate(ids) if cid in cands and cid not in dismissed]
    rows.sort(key=lambda i: cands[ids[i]].published, reverse=True)
    truncated = max(0, len(rows) - MAX_CANDIDATES)
    rows = rows[:MAX_CANDIDATES]

    scoring: dict = {"mode": None, "applied": False, "note": None}
    scores: dict[str, float] = {}
    if min_score > 0:
        scores, mode, note = _digest_scores(driver, store, user, days)
        scoring = {"mode": mode, "applied": bool(scores), "note": note}
        if scores:
            rows = [i for i in rows if scores.get(ids[i], -1.0) >= min_score]

    allowed = allowed_mask(ctx, driver)
    Q = M[rows] if rows else np.zeros((0, ctx.X.shape[1]), dtype=np.float32)
    if min_sim is None:
        min_sim = default_floor(ctx.X)
    pr = project_points(Q, ctx.X, ctx.xy, allowed, k=k, min_sim=min_sim, keep=1)
    index = ss._visible_index(driver) if rows else None
    points = []
    for n, i in enumerate(rows):
        if not pr.placed[n]:
            continue
        c = cands[ids[i]]
        j = int(pr.top_idx[n, 0])
        points.append({
            "id": c.id, "x": _r4(pr.xy[n, 0]), "y": _r4(pr.xy[n, 1]), "t": c.title[:200],
            "a": list(c.authors[:3]) + (["et al."] if len(c.authors) > 3 else []),
            "d": (c.published or "")[:10], "s": c.source, "u": c.url,
            "lib": feed_library.match_candidate(index, c), "sc": None if c.id not in scores else _r4(scores[c.id]),
            "nn": ctx.ids[j] if j >= 0 else None,
        })
    return {"state": "ready", "stale": ctx.stale, "days": days, "k": k, "min_sim": min_sim, "min_score": min_score,
            "scoring": scoring, "candidates": len(rows), "placed": len(points), "not_placed": len(rows) - len(points),
            "truncated": truncated, "points": points}
