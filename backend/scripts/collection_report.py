"""Check a private collection (``services/feed/collections.py``) against the real feed and library.

    docker exec -w /app papermanager-backend-1 python scripts/collection_report.py <slug> [--project NAME] [--user NAME]

Prints: how far apart the snippets are, the share of the stored feed that qualifies as a member for a few
quantiles, and, for a library project, how many of its papers qualify against the rest of the library.
Reads only; prints snippet titles (they are yours), never writes."""
from __future__ import annotations

import argparse
import sys

import numpy as np

sys.path.insert(0, ".")
from db.connection import get_driver  # noqa: E402
from services.feed import collections, library  # noqa: E402
from services.feed.store import get_store  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--project", default=None, help="library project to test recall on")
    ap.add_argument("--user", default="Niklas", help="whose view of the library (visibility)")
    ap.add_argument("--quantiles", default="0.90,0.93,0.95,0.97,0.98")
    a = ap.parse_args()
    store = get_store()
    col = collections.get(a.slug, store)
    print("separation:", collections.separation(col))
    s = col.mat @ col.mat.T
    np.fill_diagonal(s, -1)
    for i in np.argsort(-s.max(axis=1))[:5]:
        j = int(s[i].argmax())
        print(f"  closest pair {s[i, j]:.3f}: {col.titles[i][:60]!r} ~ {col.titles[j][:60]!r}")
    ref = store.sample_embeddings(set(), collections.REFERENCE_MAX)
    print(f"feed sample: {len(ref)} papers; needed hits: more than {col.min_fraction:.0%} of {col.k}")
    sims = ref @ col.mat.T
    ids, lib_mat = library.vectors(store)
    proj = None
    if a.project:
        from services.similar_search import _as_user
        with _as_user(a.user):
            members_ = library.project_members(get_driver())
        proj = next((m for m in members_ if m["name"].lower() == a.project.lower()), None)
    pos = {pid: i for i, pid in enumerate(ids)}
    pidx = [pos[p] for p in (proj["paper_ids"] if proj else []) if p in pos]
    rest = np.array([i for i in range(len(ids)) if i not in set(pidx)], dtype=int)
    for q in [float(x) for x in a.quantiles.split(",")]:
        tau = np.quantile(sims, q, axis=0)
        need = int(np.floor(col.min_fraction * col.k)) + 1
        feed_rate = float(((sims >= tau).sum(axis=1) >= need).mean())
        line = f"q={q:.2f}: feed members {feed_rate:6.2%}"
        if pidx:
            lh = (lib_mat[pidx] @ col.mat.T >= tau).sum(axis=1)
            rh = (lib_mat[rest] @ col.mat.T >= tau).sum(axis=1)
            line += (f" | {proj['name']} members {np.mean(lh >= need):6.2%} (median hits {int(np.median(lh))}/{col.k})"
                     f" | rest of library {np.mean(rh >= need):6.2%}")
        print(line)


if __name__ == "__main__":
    main()
