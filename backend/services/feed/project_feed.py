"""New feed papers by project: which recent preprints are closest to one project, or to each.

The page gets the same numbers from ``ranking.digest``; this module is for a process that only
reads (the MCP server): it opens the library and feed vector stores in follow mode
(``services/similar_search.py``) and never loads the embedding model. Candidates are scored with the
numpy core of ``projects.py`` (mean of the three highest cosines to the project's papers, and its
percentile among the window's candidates). No language model, nothing is written.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np

from services import similar_search as ss
from services.feed import config, library, projects
from services.feed.ranking import _wanted
from services.vectorstore import StaleStoreError

log = logging.getLogger(__name__)

DAYS_MAX = 30
EMPTY_NOTE = "no feed papers in this window for the sources and categories chosen on the feed page"
K_MAX = 50
AUTHORS = 3


class _Pool:
    """The window's candidates (as ``user`` would see them) scored against the library and every project."""

    def __init__(self, user, days, include_rated, include_owned, follow, driver):
        self.unavailable: str | None = None
        if not ss.feed_enabled():
            raise ss.FeedDisabled("The paper feed is not enabled on this instance")
        lib, why = ss._library_store(follow)
        if lib is None:
            self.unavailable = f"library: {why}"
            return
        feed = ss._FollowFeed() if follow else ss._LiveFeed()
        vs, why = ss._feed_store(feed)
        if vs is None:
            self.unavailable = f"feed: {why}"
            return
        drv = ss._driver(driver)
        with ss._as_user(user):
            rows, _ = library.visible_papers(drv, user)
            members = library.project_members(drv)
            index = ss._visible_index(drv)
        self.titles = {r["id"]: r.get("title") or "" for r in rows}
        real = [r["id"] for r in rows if not r.get("stub")]
        got = lib.get(real)
        vec_of = lambda pid: got[pid][0] if pid in got else None  # noqa: E731
        self.members = members
        self.groups = projects.build_groups(members, vec_of)
        lib_ids = [pid for pid in real if pid in got]
        lib_mat = np.vstack([got[pid][0] for pid in lib_ids]) if lib_ids else None

        since = (date.today() - timedelta(days=days)).isoformat()
        ids, X = vs.all_vectors({"published": {"gte": since}})
        cands = feed.candidates(ids)
        cfg = feed.config(user) or config.FeedConfig()
        labels = feed.labels(user)
        keep = [i for i, cid in enumerate(ids) if cid in cands and _wanted(cands[cid], cfg, None)
                and (include_rated or cid not in labels)]
        self.cands = [cands[ids[i]] for i in keep]
        self.X = X[keep] if keep else np.zeros((0, X.shape[1]), dtype=np.float32)
        self.owned = [library.match_candidate(index, c) for c in self.cands]
        self.labels = labels
        if not include_owned:
            alive = [i for i, o in enumerate(self.owned) if o is None]
            self.cands = [self.cands[i] for i in alive]
            self.X = self.X[alive] if alive else self.X[:0]
            self.owned = [None] * len(alive)
        self.lib_read, self.reads = projects.read_pool(
            self.X, self.groups, (lib_ids, lib_mat) if lib_ids else None, self.owned) if len(self.cands) else (None, [])

    def hit(self, i: int, read: projects.Closeness, nearest_key: str = "nearest_in_project") -> dict:
        c = self.cands[i]
        nearest = read.ids[int(read.nearest[i])]
        out = {
            "title": c.title, "url": c.url, "id": c.id, "published": c.published, "source": c.source,
            "authors": ", ".join(c.authors[:AUTHORS]) + (" et al." if len(c.authors) > AUTHORS else ""),
            "categories": c.categories[:3],
            "closeness": round(float(read.closeness[i]), 3), "percentile": int(round(float(read.percentile[i]))),
            nearest_key: {"paper_id": nearest, "title": self.titles.get(nearest, ""), "url": ss.paper_url(nearest)},
        }
        if self.lib_read is not None:
            out["library_closeness"] = round(float(self.lib_read.closeness[i]), 3)
            out["library_percentile"] = int(round(float(self.lib_read.percentile[i])))
        if self.owned[i]:
            out["in_library"] = ss.paper_url(self.owned[i])
        return {k: v for k, v in out.items() if v not in (None, "", [])}


def _check(days: int, k: int) -> None:
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= DAYS_MAX:
        raise ss.InvalidRequest(f"days must be a whole number from 1 to {DAYS_MAX}")
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= K_MAX:
        raise ss.InvalidRequest(f"k must be a whole number from 1 to {K_MAX}")


def _run(user, days, include_rated, include_owned, follow, driver):
    try:
        return _Pool(user, days, include_rated, include_owned, follow, driver)
    except StaleStoreError:
        p = _Pool.__new__(_Pool)
        p.unavailable = "the embedding model was changed and the index is being rebuilt"
        return p


def project_feed(user: str, project: str, *, days: int = 7, k: int = 10, include_rated: bool = False,
                 include_owned: bool = False, follow: bool = False, driver=None) -> dict:
    """The ``k`` papers of the last ``days`` days closest to one project (id or name), best first, with
    their closeness to the project, its percentile among the window, the nearest project paper and the
    closeness to the whole library. Papers already in the library and papers the user rated in the feed
    are left out unless asked for. Raises InvalidRequest, FeedDisabled."""
    _check(days, k)
    pool = _run(user, days, include_rated, include_owned, follow, driver)
    if pool.unavailable:
        return {"available": False, "reason": pool.unavailable, "hits": []}
    found = projects.find_project(pool.members, project)
    if found is None:
        names = ", ".join(m["name"] for m in pool.members[:20])
        raise ss.InvalidRequest(f"No project {project!r} among the projects you can see. Projects: {names}")
    if not any(g.id == found["id"] for g in pool.groups):
        raise ss.InvalidRequest(f"Project {found['name']!r} has fewer than {projects.MIN_PAPERS} papers with a vector")
    read = next((r for r in pool.reads if r.id == found["id"]), None)
    if read is None:                       # nothing in the window (no categories chosen, or no new papers)
        return {"available": True, "project": {"id": found["id"], "name": found["name"]}, "days": days,
                "pool": 0, "hits": [], "note": EMPTY_NOTE}
    order = np.argsort(-read.closeness)[:k]
    return {"available": True, "days": days, "pool": len(pool.cands),
            "project": {"id": read.id, "name": read.name, "papers": read.n_papers, "embedded": len(read.ids)},
            "ranked_by": "mean cosine to the project's three nearest papers", "hits": [pool.hit(int(i), read) for i in order]}


def projects_overview(user: str, *, days: int = 7, per_project: int = 3, include_rated: bool = False,
                      follow: bool = False, driver=None) -> dict:
    """Every project the user can see with the ``per_project`` closest new papers of the last ``days``
    days, plus the same for the whole library. A project with fewer than three embedded papers is listed
    without hits. Raises InvalidRequest, FeedDisabled."""
    _check(days, per_project)
    pool = _run(user, days, include_rated, False, follow, driver)
    if pool.unavailable:
        return {"available": False, "reason": pool.unavailable, "projects": []}
    scored = {r.id: r for r in pool.reads}
    out = []
    for m in pool.members:
        row = {"id": m["id"], "name": m["name"], "papers": len(m["paper_ids"])}
        r = scored.get(m["id"])
        if not any(g.id == m["id"] for g in pool.groups):
            row["note"] = f"fewer than {projects.MIN_PAPERS} papers with a vector"
        elif r is None:
            row["hits"] = []
        else:
            row["hits"] = [pool.hit(int(i), r) for i in np.argsort(-r.closeness)[:per_project]]
        out.append(row)
    res = {"available": True, "days": days, "pool": len(pool.cands), "projects": out}
    if not pool.cands:
        res["note"] = EMPTY_NOTE
    if pool.lib_read is not None:
        res["library"] = [pool.hit(int(i), pool.lib_read, "nearest") for i in np.argsort(-pool.lib_read.closeness)[:per_project]]
    return res
