"""Citation counts of library papers from OpenAlex and Semantic Scholar.

Every paper gets ``citation_count`` (int), ``citation_count_source`` (``openalex`` or
``semanticscholar``), ``citation_count_updated_at`` (when the count was written) and
``citation_count_checked_at`` (the last lookup, found or not). A paper is due when it was never
checked or its last check is older than ``stale_days`` (default 30), so new papers are counted
on the next pass and old ones refreshed once a month.

Lookup, by what the paper has:

* **DOI**: OpenAlex in batches of 50 (``cited_by_count``, a filter call: $0.0001 per batch), and
  Semantic Scholar's batch endpoint (100 ids anonymous, 500 with a key) for the DOIs OpenAlex does
  not know. arXiv DOIs (``10.48550/arXiv.<id>``) are asked at both and the larger count is kept:
  OpenAlex often holds the preprint as its own work beside the journal version, so its preprint
  count undercounts, while Semantic Scholar merges the versions.
* **No DOI** (``title_search``, papers only, not books or decks): Semantic Scholar's free
  ``/paper/search/match``. Accepted only when the title matches strictly (ratio 0.97), it has at
  least four words, and the years differ by at most one. A paper without a year is not searched.
  OpenAlex title search is not used: it costs ten times a filter call.

A count is accepted only if the title the service returns matches the library title
(``abstract_backfill.titles_match``), which guards against a wrong DOI. ``updated_at`` is not
touched (the "recently updated" sort reads it). A lookup that failed (service down, rate limited)
leaves ``citation_count_checked_at`` alone, so the paper is retried on the next pass.

Entry points: the background refresher (``start_background``, every ``CITATION_REFRESH_MINUTES``,
off with ``CITATION_COUNTS=0``), ``nudge()`` after a paper is created, the CLI
``scripts/backfill_citations.py`` and ``POST /backfill/citations``. Only DOIs and, with
``title_search``, titles leave the instance. Spec: ``.specs/022_citation_counts.md``.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

from services.abstract_backfill import (
    OPENALEX_BATCH, OPENALEX_URL, S2_BATCH_ANON, S2_BATCH_KEY, S2_URL,
    INTERVAL_OPENALEX, INTERVAL_S2_ANON, INTERVAL_S2_KEY,
    Http, SourceError, _json, _norm_title, arxiv_id_of, contact_from_env, doi_for_lookup, titles_match,
)

log = logging.getLogger(__name__)

SOURCES = ("openalex", "semanticscholar")
S2_MATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search/match"
DEFAULT_STALE_DAYS = 30
TITLE_MIN_WORDS = 4
TITLE_MAX_YEAR_GAP = 1
TITLE_FLUSH = 25
MAX_CONSECUTIVE_FAILURES = 3
MAX_ERRORS_LISTED = 50

# ── Cypher (all parameterised) ────────────────────────────────────────────────

DUE_QUERY = """
MATCH (p:Paper)
WHERE ($ids IS NULL OR p.id IN $ids)
  AND ($all OR p.citation_count_checked_at IS NULL OR p.citation_count_checked_at < $cutoff)
  AND ($with_no_doi OR (p.doi IS NOT NULL AND trim(p.doi) <> ''))
RETURN p.id AS id, p.doi AS doi, p.title AS title, p.year AS year,
       p.document_type AS document_type, p.citation_count AS citation_count
ORDER BY p.citation_count_checked_at IS NOT NULL, p.citation_count_checked_at, p.id
LIMIT $limit
"""

WRITE_QUERY = """
UNWIND $rows AS r
MATCH (p:Paper {id: r.id})
FOREACH (_ IN CASE WHEN r.checked THEN [1] ELSE [] END | SET p.citation_count_checked_at = $now)
FOREACH (_ IN CASE WHEN r.count IS NULL THEN [] ELSE [1] END |
  SET p.citation_count = r.count, p.citation_count_source = r.source, p.citation_count_updated_at = $now)
RETURN count(p) AS n
"""

STATS_QUERY = """
MATCH (p:Paper)
RETURN count(p) AS papers, count(p.citation_count) AS with_count,
       count(p.citation_count_checked_at) AS checked
"""

# ── data ──────────────────────────────────────────────────────────────────────


@dataclass
class CountHit:
    title: str
    count: int | None
    year: int | None = None


@dataclass
class _Paper:
    id: str
    title: str
    year: int | None
    document_type: str | None
    previous: int | None
    key: str | None = None
    hits: dict[str, CountHit] = field(default_factory=dict)       # source -> hit with a matching title
    mismatches: list[str] = field(default_factory=list)            # sources whose title did not match
    failed: set[str] = field(default_factory=set)                  # sources that could not answer
    outcome: str = "pending"
    source: str | None = None
    count: int | None = None


# ── parsers (pure) ────────────────────────────────────────────────────────────


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def parse_openalex(payload: dict) -> dict[str, CountHit]:
    """``/works`` result -> {doi key: CountHit}."""
    out: dict[str, CountHit] = {}
    for work in (payload or {}).get("results") or []:
        if not isinstance(work, dict):
            continue
        key = doi_for_lookup(work.get("doi"))
        if key:
            out[key] = CountHit(title=work.get("title") or work.get("display_name") or "",
                                count=_int(work.get("cited_by_count")), year=_int(work.get("publication_year")))
    return out


def parse_s2_batch(keys: list[str], payload) -> dict[str, CountHit]:
    """Batch answer (request order, ``null`` for unknown ids) -> {doi key: CountHit}."""
    out: dict[str, CountHit] = {}
    if isinstance(payload, list):
        for key, item in zip(keys, payload):
            if isinstance(item, dict):
                out[key] = CountHit(title=item.get("title") or "", count=_int(item.get("citationCount")),
                                    year=_int(item.get("year")))
    return out


def parse_s2_match(payload) -> CountHit | None:
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not data or not isinstance(data[0], dict):
        return None
    item = data[0]
    return CountHit(title=item.get("title") or "", count=_int(item.get("citationCount")), year=_int(item.get("year")))


def title_search_ok(title: str | None, year, hit: CountHit) -> bool:
    """A title-search hit names the paper: strict title match, at least four words, years at most
    one apart (preprint and journal year). No year on either side: refused."""
    if len(_norm_title(title).split()) < TITLE_MIN_WORDS:
        return False
    if not isinstance(year, int) or hit.year is None or abs(year - hit.year) > TITLE_MAX_YEAR_GAP:
        return False
    return titles_match(title, hit.title, strict=True)


def citations_per_year(count: int | None, year: int | None, today: datetime | None = None) -> float | None:
    """Count divided by the paper's age in years (at least one)."""
    if count is None or not isinstance(year, int):
        return None
    now = (today or datetime.now(timezone.utc)).year
    return round(count / max(1, now - year), 1)


# ── network ───────────────────────────────────────────────────────────────────


class _Lookup:
    """The two services behind one Http. Stops asking a service after three failed requests in a row."""

    def __init__(self, http: Http, s2_api_key: str = "", openalex_api_key: str = ""):
        self.http = http
        self.s2_key = s2_api_key.strip()
        self.oa_key = openalex_api_key.strip()
        self.s2_batch = S2_BATCH_KEY if self.s2_key else S2_BATCH_ANON
        self.s2_interval = INTERVAL_S2_KEY if self.s2_key else INTERVAL_S2_ANON
        self.failures = {s: 0 for s in SOURCES}
        self.disabled: set[str] = set()
        self.requests = {s: 0 for s in SOURCES}

    def _call(self, source: str, fn):
        if source in self.disabled:
            raise SourceError(f"{source}: disabled after {MAX_CONSECUTIVE_FAILURES} failures")
        self.requests[source] += 1
        try:
            result = fn()
        except SourceError:
            self.failures[source] += 1
            if self.failures[source] >= MAX_CONSECUTIVE_FAILURES:
                self.disabled.add(source)
            raise
        self.failures[source] = 0
        return result

    def openalex(self, keys: list[str]) -> dict[str, CountHit]:
        params = {"filter": "doi:" + "|".join(f"https://doi.org/{k}" for k in keys),
                  "per-page": str(OPENALEX_BATCH), "select": "id,doi,title,cited_by_count,publication_year"}
        if self.oa_key:
            params["api_key"] = self.oa_key
        elif "@" in self.http.contact:
            params["mailto"] = self.http.contact
        return self._call("openalex", lambda: parse_openalex(_json(
            self.http.request("GET", OPENALEX_URL, interval=INTERVAL_OPENALEX, params=params), "api.openalex.org")))

    def _s2_headers(self):
        return {"x-api-key": self.s2_key} if self.s2_key else None

    def s2(self, keys: list[str]) -> dict[str, CountHit]:
        return self._call("semanticscholar", lambda: parse_s2_batch(keys, _json(self.http.request(
            "POST", S2_URL, interval=self.s2_interval, params={"fields": "title,year,citationCount"},
            json={"ids": [f"DOI:{k}" for k in keys]}, headers=self._s2_headers()), "api.semanticscholar.org")))

    def s2_match(self, title: str) -> CountHit | None:
        def fetch():
            r = self.http.request("GET", S2_MATCH_URL, interval=self.s2_interval, headers=self._s2_headers(),
                                  params={"query": title, "fields": "title,year,citationCount"})
            if r.status_code == 404:          # "Title match not found"
                return None
            return parse_s2_match(_json(r, "api.semanticscholar.org"))
        return self._call("semanticscholar", fetch)


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


# ── the run ───────────────────────────────────────────────────────────────────


def _decide(p: _Paper) -> None:
    """Pick the count of one paper from its title-checked hits."""
    counted = {s: h for s, h in p.hits.items() if h.count is not None}
    if p.key and arxiv_id_of(p.key) and counted:
        # preprint: the larger count, since a version split only ever undercounts
        p.source, hit = max(counted.items(), key=lambda kv: kv[1].count)
        p.count = hit.count
    elif counted:
        p.source = "openalex" if "openalex" in counted else next(iter(counted))
        p.count = counted[p.source].count
    if p.count is not None:
        p.outcome = "unchanged" if p.count == p.previous else "updated"
    elif p.failed:
        p.outcome = "lookup_failed"
    elif p.mismatches:
        p.outcome = "title_mismatch"
    else:
        p.outcome = "not_found"


def run(driver, *, dry_run: bool = True, limit: int | None = None, stale_days: int = DEFAULT_STALE_DAYS,
        all_papers: bool = False, ids: Iterable[str] | None = None, title_search: bool = False,
        title_limit: int | None = None, http: Http | None = None, contact: str | None = None,
        s2_api_key: str | None = None, openalex_api_key: str | None = None,
        now: Callable[[], datetime] | None = None) -> dict:
    """Look up and store the citation counts of the papers that are due. Returns the report.

    ``dry_run`` (default) queries the services but writes nothing. ``all_papers`` ignores the
    staleness; ``ids`` restricts the run to these papers. Never raises for a failing service."""
    from config import settings

    if s2_api_key is None:
        s2_api_key = settings.semantic_scholar_api_key or ""
    if openalex_api_key is None:
        openalex_api_key = os.environ.get("OPENALEX_API_KEY", "")
    if contact is None:
        contact = contact_from_env()
    clock = now or (lambda: datetime.now(timezone.utc))
    started = clock()
    own_http = http is None
    http = http or Http(contact=contact)
    lookup = _Lookup(http, s2_api_key, openalex_api_key)
    report: dict = {"dry_run": bool(dry_run), "started_at": started.isoformat(),
                    "options": {"limit": limit, "stale_days": stale_days, "all": bool(all_papers),
                                "title_search": bool(title_search), "title_limit": title_limit},
                    "counts": {}, "per_source": {}, "errors": [], "papers": []}

    def note_error(source: str, message: str) -> None:
        log.warning("citation counts: %s: %s", source, message)
        if len(report["errors"]) < MAX_ERRORS_LISTED:
            report["errors"].append({"source": source, "message": message[:300]})

    try:
        cutoff = (started - timedelta(days=stale_days)).isoformat()
        # the properties are unknown until the first count is written; Neo4j warns about that
        with driver.session(notifications_disabled_classifications=["UNRECOGNIZED"]) as session:
            rows = [dict(r) for r in session.run(
                DUE_QUERY, ids=list(ids) if ids is not None else None, all=bool(all_papers), cutoff=cutoff,
                with_no_doi=bool(title_search), limit=limit if limit is not None and limit >= 0 else 1_000_000)]
    except Exception as exc:  # noqa: BLE001
        note_error("database", f"{type(exc).__name__}: {exc}")
        report["counts"] = {"errors": 1}
        report["finished_at"] = clock().isoformat()
        if own_http:
            http.close()
        return report

    papers = [_Paper(id=r["id"], title=r.get("title") or "", year=_int(r.get("year")),
                     document_type=r.get("document_type"), previous=_int(r.get("citation_count")))
              for r in rows]
    by_key: dict[str, list[_Paper]] = {}
    no_doi: list[_Paper] = []
    for p, r in zip(papers, rows):
        if (r.get("doi") or "").strip():
            p.key = doi_for_lookup(r.get("doi"))
            if p.key:
                by_key.setdefault(p.key, []).append(p)
            else:
                p.outcome = "invalid_doi"
        else:
            no_doi.append(p)

    def absorb(source: str, keys: list[str], hits: dict[str, CountHit]) -> None:
        for k in keys:
            hit = hits.get(k)
            for p in by_key[k]:
                if hit is None:
                    continue
                if titles_match(p.title, hit.title):
                    p.hits[source] = hit
                else:
                    p.mismatches.append(source)

    def ask(source: str, keys: list[str], size: int, fetch) -> None:
        for batch in _chunks(keys, size):
            try:
                absorb(source, batch, fetch(batch))
            except SourceError as exc:
                note_error(source, str(exc))
                for k in batch:
                    for p in by_key[k]:
                        p.failed.add(source)

    def flush(batch: list[_Paper]) -> None:
        """Decide and write these papers now, so a long pass keeps what it already found.
        A paper is marked checked unless a lookup failed; a count found while the other source
        failed (arXiv) is written but retried on the next pass. Deferred papers are left alone."""
        for p in batch:
            if p.outcome == "pending":
                _decide(p)
        writes = [{"id": p.id, "count": p.count, "source": p.source,
                   "checked": not p.failed and p.outcome != "lookup_failed"}
                  for p in batch if p.outcome != "deferred"]
        writes = [w for w in writes if w["count"] is not None or w["checked"]]
        if dry_run or not writes:
            return
        try:
            stamp = clock().isoformat()
            with driver.session() as session:
                for chunk in _chunks(writes, 500):
                    session.run(WRITE_QUERY, rows=chunk, now=stamp).consume()
        except Exception as exc:  # noqa: BLE001
            note_error("database", f"write failed: {type(exc).__name__}: {exc}")
            for p in batch:
                if p.outcome in ("updated", "unchanged"):
                    p.outcome = "write_failed"

    try:
        # 1. OpenAlex for every DOI ("," and "|" would break its filter syntax)
        oa_keys = [k for k in by_key if "," not in k and "|" not in k]
        ask("openalex", oa_keys, OPENALEX_BATCH, lookup.openalex)
        # 2. Semantic Scholar for arXiv DOIs and for what OpenAlex did not count
        s2_keys = [k for k in by_key
                   if arxiv_id_of(k) or not any(p.hits.get("openalex") and p.hits["openalex"].count is not None
                                                for p in by_key[k])]
        ask("semanticscholar", s2_keys, lookup.s2_batch, lookup.s2)
        title_ids = {p.id for p in no_doi}
        flush([p for p in papers if p.id not in title_ids])
        # 3. title match for papers without a DOI, written every TITLE_FLUSH papers. The first
        # failed search ends the phase for this run: anonymous Semantic Scholar answers 429 in
        # bursts, and each failure costs about 15 s of backoff; the rest waits for the next pass.
        searched, pending, stopped = 0, [], False
        for p in no_doi:
            pending.append(p)
            if p.document_type not in (None, "", "paper") or not isinstance(p.year, int) \
                    or len(_norm_title(p.title).split()) < TITLE_MIN_WORDS:
                p.outcome = "not_searchable"
            elif stopped or (title_limit is not None and searched >= title_limit):
                p.outcome = "deferred"
            else:
                searched += 1
                try:
                    hit = lookup.s2_match(p.title)
                except SourceError as exc:
                    note_error("semanticscholar", f"title search stopped for this run: {exc}")
                    p.failed.add("semanticscholar")
                    stopped = True
                    hit = None
                if hit is not None:
                    if title_search_ok(p.title, p.year, hit):
                        p.hits["semanticscholar"] = hit
                    else:
                        p.mismatches.append("semanticscholar")
            if len(pending) >= TITLE_FLUSH:
                flush(pending)
                pending = []
        flush(pending)
    finally:
        if own_http:
            http.close()

    counts: dict[str, int] = {"selected": len(papers)}
    for p in papers:
        counts[p.outcome] = counts.get(p.outcome, 0) + 1
    counts["errors"] = len(report["errors"])
    report["counts"] = counts
    report["per_source"] = {s: {"requests": lookup.requests[s], "disabled": s in lookup.disabled,
                                "accepted": sum(1 for p in papers if p.source == s and p.count is not None)}
                            for s in SOURCES}
    report["papers"] = [{"id": p.id, "outcome": p.outcome, "source": p.source, "count": p.count,
                         "previous": p.previous} for p in papers]
    report["finished_at"] = clock().isoformat()
    return report


def summarize_for_api(report: dict, samples: int = 50) -> dict:
    """The report without the per-paper list (ids and outcomes of at most ``samples`` papers)."""
    out = {k: v for k, v in report.items() if k != "papers"}
    out["samples"] = [{"id": p["id"], "outcome": p["outcome"], "count": p["count"]}
                      for p in report.get("papers", [])[:samples]]
    return out


def stats(driver) -> dict:
    with driver.session(notifications_disabled_classifications=["UNRECOGNIZED"]) as session:
        row = session.run(STATS_QUERY).single()
    return {"papers": row["papers"], "with_count": row["with_count"], "checked": row["checked"],
            "last_pass": _last_pass}


# ── background refresher ──────────────────────────────────────────────────────

_wake = threading.Event()
_thread: threading.Thread | None = None
_last_pass: dict | None = None
run_lock = threading.Lock()


def enabled() -> bool:
    return os.environ.get("CITATION_COUNTS", "1").strip().lower() not in ("0", "false", "no", "off")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


def nudge() -> None:
    """A paper was added: run the next pass soon instead of at the next interval."""
    _wake.set()


def run_pass(driver=None) -> dict | None:
    """One background pass (writes). Skipped when another pass or a manual run holds the lock."""
    global _last_pass
    from db.connection import get_driver

    if not run_lock.acquire(blocking=False):
        return None
    try:
        report = run(driver or get_driver(), dry_run=False,
                     limit=_env_int("CITATION_PASS_LIMIT", 3000),
                     stale_days=_env_int("CITATION_STALE_DAYS", DEFAULT_STALE_DAYS),
                     title_search=os.environ.get("CITATION_TITLE_SEARCH", "1").strip() not in ("0", "false"),
                     title_limit=_env_int("CITATION_TITLE_LIMIT", 100))
    finally:
        run_lock.release()
    _last_pass = {"finished_at": report.get("finished_at"), "counts": report.get("counts"),
                  "per_source": report.get("per_source")}
    if report["counts"].get("selected"):
        log.info("citation counts: pass %s", report["counts"])
    return report


def _loop() -> None:
    interval = _env_int("CITATION_REFRESH_MINUTES", 60) * 60
    _wake.wait(_env_int("CITATION_START_DELAY_SECONDS", 120))
    while True:
        _wake.clear()
        try:
            run_pass()
        except Exception as exc:  # noqa: BLE001 - the refresher must never die
            log.warning("citation counts: pass failed: %s", exc)
        if _wake.wait(interval):
            _wake.wait(30)            # let a burst of uploads settle into one pass


def start_background() -> None:
    global _thread
    if not enabled() or (_thread and _thread.is_alive()):
        return
    _thread = threading.Thread(target=_loop, name="citation-counts", daemon=True)
    _thread.start()
    log.info("Citation count refresher started")
