"""How close is a new paper to each project, and to the whole library?

The feed ranks by a classifier over everything the user keeps (``ranking.py``). This module adds a
second, plainer reading: the cosine closeness of a candidate to the papers of one project, and to
the visible library as a whole, in the same embedding space.

``closeness`` is the mean of the ``TOP_K`` highest cosines to the group's papers: one lucky near
duplicate does not make a project "close", and a broad project is not rewarded for its size.
``percentile`` places that number among the candidates scored in the same request (0 to 100), the
readable form: raw cosines of one embedding model sit in a narrow band and differ between projects.
A paper the user already owns never counts as its own neighbour (``exclude``).

Pure numpy; the callers (``ranking.digest`` for the page, ``project_feed.py`` for the MCP tools) bring
the vectors.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

TOP_K = 3
MIN_PAPERS = 3          # a project with fewer embedded papers is not scored: three nearest need three
CHUNK = 1024            # candidate rows scored per matrix product, to bound memory


@dataclass
class Group:
    id: str
    name: str
    ids: list[str]
    mat: np.ndarray                    # (len(ids), dim) unit vectors, same order as ids
    n_papers: int = 0                  # members of the project, with or without a vector

    def position(self) -> dict[str, int]:
        return {pid: i for i, pid in enumerate(self.ids)}


def build_groups(members: list[dict], vec_of) -> list[Group]:
    """Groups from ``members`` (``library.project_members``) and ``vec_of(id) -> vector | None``;
    a project with fewer than ``MIN_PAPERS`` embedded papers is left out."""
    groups = []
    for m in members:
        ids, vecs = [], []
        for pid in m["paper_ids"]:
            v = vec_of(pid)
            if v is not None:
                ids.append(pid)
                vecs.append(v)
        if len(ids) >= MIN_PAPERS:
            groups.append(Group(m["id"], m["name"], ids, np.vstack(vecs).astype(np.float32), len(m["paper_ids"])))
    return groups


def score(X: np.ndarray, ids: list[str], mat: np.ndarray, exclude: list[str | None] | None = None):
    """``(closeness, nearest)`` of every row of ``X`` against the group ``(ids, mat)``: the mean of the
    ``TOP_K`` highest cosines and the index of the single nearest group paper. ``exclude[i]`` is a
    group paper that row ``i`` is itself (an owned paper), left out for that row."""
    n = len(X)
    if n == 0 or len(ids) == 0:
        return np.zeros(0), np.zeros(0, dtype=int)
    pos = {pid: i for i, pid in enumerate(ids)}
    k = min(TOP_K, len(ids))
    closeness = np.zeros(n)
    nearest = np.zeros(n, dtype=int)
    for a in range(0, n, CHUNK):
        sims = X[a:a + CHUNK] @ mat.T
        if exclude is not None:
            for r in range(sims.shape[0]):
                col = pos.get(exclude[a + r]) if exclude[a + r] else None
                if col is not None:
                    sims[r, col] = -1.0
        nearest[a:a + CHUNK] = sims.argmax(axis=1)
        top = np.partition(sims, sims.shape[1] - k, axis=1)[:, -k:] if sims.shape[1] > k else sims
        closeness[a:a + CHUNK] = top.mean(axis=1)
    return closeness, nearest


def percentile(values: np.ndarray) -> np.ndarray:
    """Each value's place among all of them, 0 (lowest) to 100 (highest); ties share the lower place."""
    n = len(values)
    if n == 0:
        return np.zeros(0)
    if n == 1:
        return np.full(1, 100.0)
    below = np.searchsorted(np.sort(values), values, side="left")
    return 100.0 * below / (n - 1)


@dataclass
class Closeness:
    """One group's reading of the pool: arrays with one entry per pool row."""
    id: str
    name: str
    closeness: np.ndarray
    percentile: np.ndarray
    nearest: np.ndarray                # row index into ``ids``
    ids: list[str]
    n_papers: int

    def at(self, i: int, titles: dict[str, str]) -> dict:
        pid = self.ids[int(self.nearest[i])]
        return {"id": self.id, "name": self.name, "closeness": round(float(self.closeness[i]), 3),
                "percentile": int(round(float(self.percentile[i]))),
                "nearest": {"paper_id": pid, "title": titles.get(pid, "")}}


def read_pool(X: np.ndarray, groups: list[Group], library: tuple[list[str], np.ndarray] | None = None,
              exclude: list[str | None] | None = None) -> tuple[Closeness | None, list[Closeness]]:
    """The library reading (when ``library`` = ``(ids, matrix)`` is given) and one reading per group."""
    def one(gid, name, ids, mat, n_papers):
        c, near = score(X, ids, mat, exclude)
        return Closeness(gid, name, c, percentile(c), near, ids, n_papers)

    lib = one("", "library", library[0], library[1], len(library[0])) if library is not None and len(library[0]) else None
    return lib, [one(g.id, g.name, g.ids, g.mat, g.n_papers) for g in groups]


def find_project(members: list[dict], key: str) -> dict | None:
    """A project (a ``library.project_members`` row) by id, else by exact name (case-blind), else by the
    one name that contains ``key``."""
    key = (key or "").strip()
    if not key:
        return None
    for m in members:
        if m["id"] == key:
            return m
    low = key.lower()
    for m in members:
        if m["name"].lower() == low:
            return m
    part = [m for m in members if low in m["name"].lower()]
    return part[0] if len(part) == 1 else None
