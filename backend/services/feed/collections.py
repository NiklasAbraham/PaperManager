"""Private collections: how close is a new paper to a set of texts you wrote yourself?

A *project* of the library says what you keep; a large one (a thesis, say) is broadly represented, so
"99 % close to the project" is a weak statement. A *collection* is the other reading: a folder of short
texts, each describing one topic you work on (the abstract of the paper you would like to receive),
written in several variants. Every text is embedded the way a paper is (title, newline, abstract; the
same model, ``services.library_search.semantic.paper_text``) and a candidate is compared with each of them.

A candidate **hits** a snippet when its cosine reaches that snippet's threshold. The threshold is the
``quantile`` (default 0.95) of the snippet's cosines over a sample of the whole stored feed, so it does
not depend on the window asked for, and "hit" means "among the closest 5 % of everything the feed holds".
A candidate is a **member** when it hits more than ``min_fraction`` (default one half) of the snippets:
it is near many separate topics of the collection, not near one of them by luck. Candidates are ordered
by the number of hits, then by their mean margin over the thresholds.

On disk (never in git: ``backend/collections/`` is ignored; override with ``COLLECTIONS_DIR``)::

    <dir>/<slug>/NNN_anything.txt     one snippet each: first line the title, the rest the text
    <dir>/<slug>/collection.json      optional: {"name": ..., "quantile": 0.95, "min_fraction": 0.5}

Embedded snippets are cached next to the texts (``.vectors-<hash>.npz``) and rebuilt when a text or the
embedding model changes. Nothing here knows what the texts say.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from services.vectorstore import model_config

log = logging.getLogger(__name__)

MIN_SNIPPETS = 3
QUANTILE = 0.95
MIN_FRACTION = 0.5
REFERENCE_MAX = 20000          # feed vectors sampled to set the thresholds
REFERENCE_MIN = 200            # fewer than this and a threshold means nothing
REFERENCE_TTL = 3600.0         # seconds a sample is reused
CHUNK = 2048
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class UnknownCollection(ValueError):
    """No collection of that name (or it holds fewer than ``MIN_SNIPPETS`` texts)."""


class CollectionUnavailable(RuntimeError):
    """The collection exists but cannot be read now (no embedded feed to calibrate against, model stale)."""


def root() -> Path:
    env = os.environ.get("COLLECTIONS_DIR", "").strip()
    return Path(env) if env else Path(__file__).resolve().parents[2] / "collections"


@dataclass
class Definition:
    slug: str
    name: str
    titles: list[str]
    texts: list[str]
    quantile: float
    min_fraction: float

    def digest(self) -> str:
        h = hashlib.sha1()
        for t in self.texts:
            h.update(t.encode("utf-8") + b"\0")
        return h.hexdigest()[:16]


@dataclass
class Collection:
    slug: str
    name: str
    titles: list[str]
    mat: np.ndarray                   # (K, dim) unit vectors
    tau: np.ndarray                   # (K,) hit thresholds
    quantile: float
    min_fraction: float
    reference_rate: float             # share of the calibration sample that are members

    @property
    def k(self) -> int:
        return len(self.titles)

    def needed(self) -> int:
        """Hits a candidate needs to be a member: strictly more than ``min_fraction`` of the snippets."""
        return int(np.floor(self.min_fraction * self.k)) + 1

    def info(self) -> dict:
        return {"slug": self.slug, "name": self.name, "snippets": self.k, "quantile": self.quantile,
                "needed": self.needed(), "reference_rate": round(self.reference_rate, 4)}


@dataclass
class Reading:
    """One collection's reading of a pool: arrays with one entry per pool row."""
    collection: Collection
    hits: np.ndarray                  # int, snippets hit
    margin: np.ndarray                # mean over snippets of (cosine - threshold)
    best: np.ndarray                  # index of the snippet with the largest margin

    def member(self, min_hits: int | None = None) -> np.ndarray:
        return self.hits >= (self.collection.needed() if min_hits is None else min_hits)

    def at(self, i: int) -> dict:
        c = self.collection
        return {"slug": c.slug, "name": c.name, "hits": int(self.hits[i]), "of": c.k,
                "member": bool(self.hits[i] >= c.needed()), "margin": round(float(self.margin[i]), 4),
                "nearest": c.titles[int(self.best[i])]}

    def order_key(self, i: int) -> tuple:
        return (-int(self.hits[i]), -float(self.margin[i]))


# ── reading the folder ────────────────────────────────────────────────────────

def _read_definition(slug: str) -> Definition:
    if not _SLUG.match(slug or ""):
        raise UnknownCollection(f"No collection {slug!r}")
    d = root() / slug
    if not d.is_dir():
        raise UnknownCollection(f"No collection {slug!r}")
    files = sorted(p for p in d.glob("*.txt") if not p.name.startswith("."))
    texts, titles = [], []
    for p in files:
        t = p.read_text(encoding="utf-8").strip()
        if t:
            texts.append(t)
            titles.append(t.splitlines()[0].strip()[:200])
    if len(texts) < MIN_SNIPPETS:
        raise UnknownCollection(f"Collection {slug!r} has fewer than {MIN_SNIPPETS} texts")
    meta = {}
    cfg = d / "collection.json"
    if cfg.is_file():
        try:
            meta = json.loads(cfg.read_text(encoding="utf-8"))
        except ValueError:
            log.warning("Collection %s: collection.json is not valid JSON, defaults used", slug)
    q = float(meta.get("quantile", QUANTILE))
    f = float(meta.get("min_fraction", MIN_FRACTION))
    if not (0.5 <= q < 1.0 and 0.0 <= f < 1.0):
        raise CollectionUnavailable(f"Collection {slug!r}: quantile must be in [0.5, 1) and min_fraction in [0, 1)")
    return Definition(slug, str(meta.get("name") or slug.replace("_", " ").replace("-", " ").title()),
                      titles, texts, q, f)


def available() -> list[dict]:
    """The collections on disk, without embedding anything: ``[{slug, name, snippets}]`` by name."""
    out = []
    base = root()
    if not base.is_dir():
        return out
    for d in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
        try:
            df = _read_definition(d.name)
        except (UnknownCollection, CollectionUnavailable):
            continue
        out.append({"slug": df.slug, "name": df.name, "snippets": len(df.texts)})
    return sorted(out, key=lambda r: r["name"].lower())


# ── embedding and calibration ─────────────────────────────────────────────────

def _vectors(df: Definition, embed) -> np.ndarray:
    spec = model_config.current()
    key = hashlib.sha1((df.digest() + repr(spec.space_key())).encode()).hexdigest()[:16]
    cache = root() / df.slug / f".vectors-{key}.npz"
    if cache.is_file():
        try:
            with np.load(cache) as z:
                mat = z["mat"]
            if mat.shape == (len(df.texts), spec.dim):
                return mat.astype(np.float32)
        except Exception:  # noqa: BLE001 — a damaged cache is rebuilt
            log.warning("Collection %s: vector cache unreadable, embedding again", df.slug)
    mat = np.asarray(embed(df.texts), dtype=np.float32)
    try:
        for old in cache.parent.glob(".vectors-*.npz"):
            old.unlink()
        np.savez_compressed(cache, mat=mat)
    except OSError:
        log.warning("Collection %s: could not write the vector cache", df.slug)
    return mat


_lock = threading.Lock()
_ref: tuple[float, int, np.ndarray] | None = None        # (taken at, store size, sample)
_built: dict[str, tuple[tuple, Collection]] = {}


def forget() -> None:
    """Drop every cache held in memory (tests, and after the folder changed on purpose)."""
    global _ref
    with _lock:
        _ref = None
        _built.clear()


def _reference(store) -> np.ndarray:
    global _ref
    with _lock:
        if _ref and time.time() - _ref[0] < REFERENCE_TTL:
            return _ref[2]
    sample = store.sample_embeddings(set(), REFERENCE_MAX)
    with _lock:
        _ref = (time.time(), len(sample), sample)
    return sample


def get(slug: str, store, embed=None) -> Collection:
    """The collection ``slug`` ready to score: texts embedded (cached on disk) and thresholds set from the
    feed in ``store``. Raises UnknownCollection, CollectionUnavailable."""
    df = _read_definition(slug)
    if embed is None:
        from services.conferences.embedder import embed as embed  # noqa: PLC0415 — loads the model only when used
    ref = _reference(store)
    if len(ref) < REFERENCE_MIN:
        raise CollectionUnavailable(f"The feed holds only {len(ref)} embedded papers; "
                                    f"at least {REFERENCE_MIN} are needed to set the thresholds")
    sig = (df.digest(), df.quantile, df.min_fraction, repr(model_config.current().space_key()), _bucket(len(ref)))
    with _lock:
        hit = _built.get(slug)
        if hit and hit[0] == sig:
            return hit[1]
    mat = _vectors(df, embed)
    sims = ref @ mat.T
    tau = np.quantile(sims, df.quantile, axis=0).astype(np.float32)
    rate = float(((sims >= tau).sum(axis=1) >= int(np.floor(df.min_fraction * len(df.texts))) + 1).mean())
    col = Collection(df.slug, df.name, df.titles, mat, tau, df.quantile, df.min_fraction, rate)
    with _lock:
        _built[slug] = (sig, col)
    return col


def _bucket(n: int) -> int:
    """Coarse size of the calibration sample: a refresh that adds a few papers keeps the thresholds."""
    return int(np.log2(max(n, 1)) * 2)


# ── scoring ───────────────────────────────────────────────────────────────────

def read(X: np.ndarray, col: Collection) -> Reading:
    """Hits, margin and nearest snippet of every row of ``X`` (unit vectors) against ``col``."""
    n = len(X)
    hits = np.zeros(n, dtype=int)
    margin = np.zeros(n)
    best = np.zeros(n, dtype=int)
    for a in range(0, n, CHUNK):
        d = X[a:a + CHUNK] @ col.mat.T - col.tau
        hits[a:a + CHUNK] = (d >= 0).sum(axis=1)
        margin[a:a + CHUNK] = d.mean(axis=1)
        best[a:a + CHUNK] = d.argmax(axis=1)
    return Reading(col, hits, margin, best)


def separation(col: Collection) -> dict:
    """How far apart the snippets are: for each, the cosine to its nearest other snippet; mean and max."""
    s = col.mat @ col.mat.T
    np.fill_diagonal(s, -1.0)
    nearest = s.max(axis=1)
    off = s[~np.eye(col.k, dtype=bool)]
    return {"snippets": col.k, "mean_pairwise": round(float(off.mean()), 3),
            "mean_nearest_other": round(float(nearest.mean()), 3), "max_nearest_other": round(float(nearest.max()), 3)}
