#!/usr/bin/env python
"""Look up citation counts of library papers from OpenAlex and Semantic Scholar.

Run inside the backend container (the API need not be up; this talks to Neo4j directly):

    python scripts/backfill_citations.py                         # dry run of the papers that are due
    python scripts/backfill_citations.py --apply                 # write them
    python scripts/backfill_citations.py --apply --title-search  # also papers without a DOI, by title
    python scripts/backfill_citations.py --apply --all           # refresh every paper, due or not

A paper is due when it was never looked up or its last lookup is older than ``--stale-days``
(default 30). The background refresher does the same every hour, so this script is for a first
fill or a forced refresh. Options: ``--limit N``, ``--title-limit N`` (title searches per run),
``--report PATH`` (per-paper JSON: ids, outcomes, counts; no titles). ``SEMANTIC_SCHOLAR_API_KEY``
and ``OPENALEX_API_KEY`` raise the services' rate limits. See docs/user-guide/citation-counts.md.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db.connection import get_driver  # noqa: E402
from services import citation_counts  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write to the database (default: dry run)")
    ap.add_argument("--all", action="store_true", help="every paper, not only those that are due")
    ap.add_argument("--stale-days", type=int, default=citation_counts.DEFAULT_STALE_DAYS,
                    help="a count older than this is refreshed (default 30)")
    ap.add_argument("--limit", type=int, help="process at most N papers")
    ap.add_argument("--title-search", action="store_true", help="also papers without a DOI, by title")
    ap.add_argument("--title-limit", type=int, help="at most N title searches")
    ap.add_argument("--report", type=Path, help="write the per-paper JSON report here")
    return ap


def main(argv: list[str] | None = None, driver=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    report = citation_counts.run(
        driver or get_driver(), dry_run=not args.apply, limit=args.limit, stale_days=args.stale_days,
        all_papers=args.all, title_search=args.title_search, title_limit=args.title_limit)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("dry_run", "counts", "per_source", "errors")}, indent=2))
    return 1 if report["counts"].get("errors") and not report["counts"].get("selected") else 0


if __name__ == "__main__":
    raise SystemExit(main())
