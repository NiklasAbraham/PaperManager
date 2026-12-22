"""The digest: score stored candidates for one user and say why.

Everything the user's library contributes is read per request with the user's visibility,
so the result only ever reflects papers that user may see. The fitted model is cached per
user and refitted when the set of signals changes or after 24 hours.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from services.feed import collections, config, library, model, projects
from services.feed.store import FeedStore
from services.vectorstore import model_config

log = logging.getLogger(__name__)

NEIGHBOURS = 3

_lock = threading.Lock()
_models: dict[str, model.Model] = {}
_info: dict[str, dict] = {}          # last digest facts per user, for the status strip
_fitting: set[str] = set()


def forget(user: str | None = None) -> None:
    """Drop cached models (all, or one user's). For tests and after bulk changes."""
    with _lock:
        if user is None:
            _models.clear()
            _info.clear()
        else:
            _models.pop(user, None)
            _info.pop(user, None)


def user_info(user: str) -> dict:
    with _lock:
        return dict(_info.get(user) or {})


# ── training set ──────────────────────────────────────────────────────────────

def _entries(rows: list[dict], single_user: bool, labels: dict[str, tuple[int, str]]):
    """(positives, negatives) as lists of (key, kind, weight, added_at). ``kind`` is 'lib' or 'feed'."""
    pos, neg = [], []
    for r in rows:
        # Rating, bookmark and reading status are global: they speak for this user only on a
        # single-user instance or for papers the user added. "Kept" is derived per user.
        shared = single_user or r.get("mine")
        kept = bool(not r.get("stub") and r.get("has_text") and (r.get("mine") or r.get("in_project")))
        lab = model.library_label(
            r.get("rating") if shared else None, r.get("bookmarked") if shared else None,
            r.get("status") if shared else None, r.get("highlights") if shared else None, kept=kept)
        if lab is None:
            continue
        (pos if lab[0] > 0 else neg).append((r["id"], "lib", lab[1], str(r.get("created_at") or "")))
    for cid, (value, at) in labels.items():
        (pos if value == 1 else neg).append((cid, "feed", 1.0, at))
    return pos, neg


def _signature(pos, neg) -> str:
    h = hashlib.sha1()
    for tag, items in (("p", pos), ("n", neg)):
        for key, kind, w, _ in sorted(items):
            h.update(f"{tag}|{kind}|{key}|{w};".encode())
    return h.hexdigest()


def build_training_set(store: FeedStore, pos, neg, lib_vec: dict[str, np.ndarray], signature: str,
                       user: str) -> model.TrainingSet:
    cand_vec = store.get_embeddings([k for k, kind, *_ in pos + neg if kind == "feed"])

    def vec(key, kind):
        return (lib_vec if kind == "lib" else cand_vec).get(key)

    p = [(vec(k, kind), w, at) for k, kind, w, at in pos if vec(k, kind) is not None]
    n = [(vec(k, kind), w) for k, kind, w, _ in neg if vec(k, kind) is not None]
    labelled = set(store.labels(user))
    return model.TrainingSet(
        pos=model.stack([v for v, _, _ in p]), pos_weight=np.array([w for _, w, _ in p], dtype=np.float64),
        pos_time=[at for _, _, at in p],
        neg=model.stack([v for v, _ in n]), neg_weight=np.array([w for _, w in n], dtype=np.float64),
        random_neg=store.sample_embeddings(labelled, model.RANDOM_NEGATIVES_MAX),
        signature=(signature,),
    )


def _fit_in_background(user: str, ts: model.TrainingSet) -> None:
    def work():
        try:
            m = model.fit_model(ts)
            with _lock:
                _models[user] = m
        except Exception:  # noqa: BLE001
            log.exception("Feed: background fit failed")
        finally:
            with _lock:
                _fitting.discard(user)

    with _lock:
        if user in _fitting:
            return
        _fitting.add(user)
    threading.Thread(target=work, name="feed-fit", daemon=True).start()


def _model_for(store: FeedStore, user: str, pos, neg, lib_vec, signature: str) -> model.Model | None:
    """The classifier for this signal set: the cached one, a fresh fit when that is cheap, or
    None (similarity ranking now, a fit in the background)."""
    with _lock:
        cached = _models.get(user)
    if cached and cached.signature == (signature,) and time.time() - cached.fitted_at < model.MODEL_MAX_AGE:
        return cached
    ts = build_training_set(store, pos, neg, lib_vec, signature, user)
    if len(ts.pos) < model.MIN_POSITIVES:
        return None
    if ts.n_rows <= model.FIT_MAX_ROWS:
        m = model.fit_model(ts)
        with _lock:
            _models[user] = m
        return m
    _fit_in_background(user, ts)
    return cached if cached and cached.signature == (signature,) else None


# ── digest ────────────────────────────────────────────────────────────────────

def _wanted(c, cfg: config.FeedConfig, source: str | None) -> bool:
    if c.source not in cfg.sources or (source and c.source != source):
        return False
    if c.source == "arxiv":
        return bool(set(c.categories) & set(cfg.arxiv_categories))
    return True


class UnknownProject(ValueError):
    """The project asked for does not exist, is not visible, or has too few embedded papers."""


UnknownCollection = collections.UnknownCollection


SORTS = ("score", "library")


def _listed() -> list[dict]:
    """Collections on disk, for the "Rank by" choices when nothing was scored (no candidates in the window)."""
    try:
        return collections.available()
    except Exception:  # noqa: BLE001
        return []


def _collection_reads(store: FeedStore, X: np.ndarray, chosen: str | None) -> list[collections.Reading]:
    """One reading per private collection on disk. A collection that cannot be read is skipped with a log
    line, unless it is the one asked for: then the error goes to the caller."""
    out = []
    for info in _listed():
        try:
            out.append(collections.read(X, collections.get(info["slug"], store)))
        except collections.UnknownCollection:
            continue
        except collections.CollectionUnavailable as exc:
            if info["slug"] == chosen:
                raise
            log.warning("Feed: collection %s skipped: %s", info["slug"], exc)
        except Exception:  # noqa: BLE001
            if info["slug"] == chosen:
                raise
            log.exception("Feed: collection %s skipped", info["slug"])
    if chosen and not any(r.collection.slug == chosen for r in out):
        collections.get(chosen, store)                       # raises UnknownCollection / CollectionUnavailable
    return out
PROJECTS_PER_ITEM = 3


def _members(driver, strict: bool) -> list[dict]:
    """The user's projects with their papers. The project readout is an extra: when the query fails
    the digest still ranks, unless a project was asked for by name."""
    try:
        return library.project_members(driver)
    except Exception:  # noqa: BLE001
        if strict:
            raise
        log.exception("Feed: project closeness skipped, the project query failed")
        return []


def digest(driver, store: FeedStore, user: str, *, days: int | None = None, skip: int = 0, limit: int = 30,
           include_rated: bool = False, source: str | None = None, now: datetime | None = None,
           with_neighbours: bool = True, only_ids: list[str] | None = None,
           project: str | None = None, sort: str = "score", collection: str | None = None,
           members_only: bool = True) -> dict:
    """Ranked candidates for ``user``. With ``only_ids`` (a trending list) the pool is exactly those
    candidates, whatever their date, source or label, and they keep the given order; each still
    gets its score and its nearest library papers.

    Every item also carries its closeness to the whole library (``library_closeness``) and to the
    user's projects (``projects``, the best three by percentile; ``services/feed/projects.py``).
    ``project`` (id or name) ranks by closeness to that project instead of the classifier score and
    puts it first in each item's ``projects``; ``sort="library"`` ranks by closeness to the whole
    library. Raises ``UnknownProject``. Papers the user owns are ranked last either way.

    Every item also carries its reading of each private collection on disk (``collections``,
    ``services/feed/collections.py``: snippets hit, member or not). ``collection`` (a slug) ranks by that
    collection's hits and, unless ``members_only`` is false, keeps only the papers that are members; it
    overrides ``project``, ``sort`` and the user's minimum score. Raises ``UnknownCollection``,
    ``collections.CollectionUnavailable``."""
    from services.library_lookup import build_index

    cfg = store.get_config(user) or config.FeedConfig()
    days = days or cfg.digest_days
    now = now or datetime.now(timezone.utc)
    rows, single_user = library.visible_papers(driver, user)
    labels = store.labels(user)
    pos, neg = _entries(rows, single_user, labels)

    visible = {r["id"] for r in rows}
    lib_ids, lib_mat = library.vectors(store, visible)
    lib_vec = {pid: lib_mat[i] for i, pid in enumerate(lib_ids)}

    if sort not in SORTS:
        raise ValueError(f"sort must be one of {', '.join(SORTS)}")
    members = _members(driver, strict=bool(project))
    groups = projects.build_groups(members, lib_vec.get)
    chosen = None
    if project:
        found = projects.find_project(members, project)
        if found is None:
            raise UnknownProject(f"No project {project!r} among the projects you can see")
        chosen = next((g for g in groups if g.id == found["id"]), None)
        if chosen is None:
            raise UnknownProject(f"Project {found['name']!r} has fewer than {projects.MIN_PAPERS} papers with a vector")

    if only_ids is not None:
        pool = store.embedded_by_ids(only_ids)
    else:
        pool = [c for c in store.embedded_since((now - timedelta(days=days)).date().isoformat())
                if _wanted(c, cfg, source) and (include_rated or c.id not in labels)]

    sig = _signature(pos, neg)
    n_pos_vec = sum(1 for k, kind, *_ in pos if kind == "lib" and k in lib_vec) \
        + sum(1 for k, kind, *_ in pos if kind == "feed")
    m = _model_for(store, user, pos, neg, lib_vec, sig) if n_pos_vec >= model.MIN_POSITIVES and pool else None

    X = np.vstack([c.emb for c in pool]) if pool else np.zeros((0, model_config.dim()), dtype=np.float32)
    if m is not None:
        mode, scores = "classifier", m.score(X)
    elif n_pos_vec >= model.MIN_POSITIVES and not pool:
        mode, scores = "classifier", np.zeros(0)
    elif n_pos_vec > 0:
        mode = "similarity"
        cand_pos = store.get_embeddings([k for k, kind, *_ in pos if kind == "feed"])
        P = model.stack([lib_vec[k] for k, kind, *_ in pos if kind == "lib" and k in lib_vec]
                        + list(cand_pos.values()))
        scores = model.similarity_scores(P, X)
    else:
        mode, scores = "newest", None

    index = build_index([[r["id"], r.get("doi"), r.get("title")] for r in rows])
    titles = {r["id"]: r.get("title") or "" for r in rows}
    owned = [library.match_candidate(index, c) for c in pool]

    # Closeness to the whole library (reference stubs left out) and to each project.
    stubs = {r["id"] for r in rows if r.get("stub")}
    keep = [i for i, pid in enumerate(lib_ids) if pid not in stubs]
    real = ([lib_ids[i] for i in keep], lib_mat[keep]) if keep else None
    lib_read, reads = projects.read_pool(X, groups, real, owned) if pool else (None, [])
    chosen_read = next((r for r in reads if chosen and r.id == chosen.id), None)
    coll_reads = _collection_reads(store, X, collection) if pool else []
    coll_pick = next((r for r in coll_reads if r.collection.slug == collection), None) if collection else None
    if collection and not pool:
        collections.get(collection, store)            # unknown or unavailable still says so on an empty window
    coll_member = coll_pick.member() if coll_pick is not None else None

    items = []
    for i, c in enumerate(pool):
        score = None if scores is None else float(scores[i])
        if coll_pick is not None:
            if members_only and not coll_member[i]:
                continue
        elif only_ids is None and score is not None and cfg.min_score > 0 and score < cfg.min_score:
            continue
        items.append((c, score, owned[i], i))

    def closeness(t):
        if chosen_read is not None:
            return float(chosen_read.closeness[t[3]])
        return float(lib_read.closeness[t[3]]) if lib_read is not None else 0.0

    if only_ids is not None:
        pass                                                 # keep the list's own order
    elif coll_pick is not None:
        items.sort(key=lambda t: (t[2] is not None, *coll_pick.order_key(t[3])))
    elif chosen_read is not None or (sort == "library" and lib_read is not None):
        items.sort(key=lambda t: (t[2] is not None, -closeness(t)))
    elif scores is None:
        items.sort(key=lambda t: t[0].published, reverse=True)
        items.sort(key=lambda t: t[2] is not None)           # stable: papers already owned go last
    else:
        items.sort(key=lambda t: (t[2] is not None, -t[1]))
    total = len(items)
    page = items[skip:skip + limit]

    out = []
    for c, score, lib_id, i in page:
        neighbours = []
        if len(lib_ids) and with_neighbours:
            sims = lib_mat @ X[i]
            if lib_id in lib_vec:
                sims[lib_ids.index(lib_id)] = -1.0    # a paper the user owns is not its own neighbour
            for j in np.argsort(-sims)[:NEIGHBOURS]:
                if sims[j] < 0:
                    break
                neighbours.append({"paper_id": lib_ids[j], "title": titles.get(lib_ids[j], ""),
                                   "similarity": round(float(sims[j]), 3)})
        ranked = sorted(reads, key=lambda r: (-r.percentile[i], -r.closeness[i]))
        if chosen_read is not None:
            ranked = [chosen_read] + [r for r in ranked if r is not chosen_read]
        out.append({**c.to_public(), "score": None if score is None else round(score, 4),
                    "neighbours": neighbours, "in_library": lib_id is not None, "library_paper_id": lib_id,
                    "my_label": labels[c.id][0] if c.id in labels else None,
                    "library_closeness": None if lib_read is None else
                    {"closeness": round(float(lib_read.closeness[i]), 3), "percentile": int(float(lib_read.percentile[i]))},
                    "projects": [r.at(i, titles) for r in ranked[:PROJECTS_PER_ITEM]],
                    "collections": [r.at(i) for r in coll_reads]})

    info = {"mode": mode, "positives": n_pos_vec, "quality": m.quality if m else None}
    if only_ids is None:
        with _lock:
            _info[user] = info
    return {"mode": mode, "total": total, "days": days, "skip": skip, "limit": limit,
            "positives": n_pos_vec, "quality": info["quality"], "items": out,
            "project": chosen.id if chosen else None,
            "sort": "collection" if coll_pick is not None else "project" if chosen else sort,
            "collection": collection if coll_pick is not None else None,
            "collections": [r.collection.info() for r in coll_reads] if coll_reads else _listed(),
            "projects": [{"id": g.id, "name": g.name, "n_papers": g.n_papers, "embedded": len(g.ids)} for g in groups]}
