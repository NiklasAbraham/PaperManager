# Citation counts — developer context

Every paper carries how often it is cited, looked up by DOI (or, for papers without one, by title)
from OpenAlex and Semantic Scholar, kept fresh by a background thread. The library list sorts by it
(`sort=citations_desc`), the paper card and the detail sidebar show it, and the MCP tool
`get_paper_detail` returns it.

Code: `backend/services/citation_counts.py` (reuses `Http`, `doi_for_lookup` and `titles_match` of
`services/abstract_backfill.py`), CLI `backend/scripts/backfill_citations.py`, routes
`POST /backfill/citations` and `GET /backfill/citations` in `backend/routers/backfill.py`, thread
started in `main.lifespan`, `nudge()` called by `db.queries.papers.create_paper`.
Tests: `backend/tests/test_citation_counts.py` (test Neo4j and `httpx.MockTransport`; no network).
Frontend: `frontend/src/lib/citations.ts` (citations per year, source line), `PaperDetail.tsx`.
User guide: `docs/user-guide/citation-counts.md`.

## Properties on `Paper`

| Property | Meaning |
|---|---|
| `citation_count` | integer, the accepted count |
| `citation_count_source` | `openalex` or `semanticscholar` |
| `citation_count_updated_at` | ISO UTC time the count was written |
| `citation_count_checked_at` | ISO UTC time of the last lookup, found or not |

`updated_at` is not touched (the `updated_desc` sort reads it). The 31 counts written by the old
Semantic Scholar metadata lookup have no `checked_at` and are refreshed on the first pass.

## Selection

Due: `citation_count_checked_at` missing or older than `stale_days` (30), never-checked papers first,
then oldest check first, cut at `limit`. Without `title_search` only papers with a non-empty `doi`
are selected. Reference stubs (`from-references`) are included: a count costs a share of one batch
call. A stored DOI that `doi_for_lookup` rejects is `invalid_doi` and marked checked.

## Sources

1. **OpenAlex** `GET /works?filter=doi:a|b|…` (50 per call, `select=id,doi,title,cited_by_count,
   publication_year`). A filter call costs $0.0001 of OpenAlex's usage budget: without a key the IP
   shares $0.10 a day (about 1,000 calls), with `OPENALEX_API_KEY` (free, `api_key=` param) $1 a day.
   The whole library (about 160 calls for 7,900 DOIs) costs $0.02.
2. **Semantic Scholar** `POST /graph/v1/paper/batch` (100 ids anonymous, 500 with
   `SEMANTIC_SCHOLAR_API_KEY`), for every arXiv DOI and every DOI OpenAlex has no count for.
3. **Title match** (`title_search`, papers without a DOI): Semantic Scholar
   `GET /graph/v1/paper/search/match` (free). Not OpenAlex: a title search there costs $0.001, ten
   times a filter call. Only `document_type` paper (or unset), only with a year, only titles of at
   least four words; `title_limit` caps the searches per run (`deferred` beyond it, not marked checked).

A hit counts only if its title matches the library title (`titles_match`, ratio 0.88; title search
strict, 0.97, and `|year − hit year| ≤ 1`). Choice: for an arXiv DOI the **larger** count of the two
sources (OpenAlex often keeps the preprint as a separate work beside the journal version, so its
preprint count undercounts; Semantic Scholar merges versions; Attention Is All You Need: OpenAlex
128,511, S2 205,716 on 29 Nov 2026); otherwise OpenAlex, else Semantic Scholar.

Anonymous Semantic Scholar answers 429 often; `Http` retries with backoff (about 15 s per failed
request) and a source stops for the rest of the run after three failed requests in a row. The title
phase stops at its first failed search: the remaining papers are `deferred` to the next pass (the first
live pass, 29 Nov 2026, spent over an hour in 429 backoff before this rule).

## Outcomes and writes

`updated`, `unchanged`, `not_found`, `title_mismatch`, `lookup_failed`, `invalid_doi`,
`not_searchable`, `deferred`, `write_failed`. Results are written as they come: the DOI papers once
both DOI phases are done, title-searched papers every 25. One `UNWIND` write per 500 papers sets the count
(when there is one) and `checked_at` unless a source failed for that paper: a paper whose lookup
failed is retried on the next pass; an arXiv paper with one source's count is written but retried.

## Background refresher

`start_background()` in the lifespan (off with `CITATION_COUNTS=0`; `tests/conftest.py` sets it).
First pass `CITATION_START_DELAY_SECONDS` (120) after start, then every `CITATION_REFRESH_MINUTES`
(60); each pass writes, at most `CITATION_PASS_LIMIT` (3000) papers and `CITATION_TITLE_LIMIT` (100)
title searches (`CITATION_TITLE_SEARCH=0` turns those off), stale after `CITATION_STALE_DAYS` (30).
`nudge()` (from `create_paper`) wakes it; it waits 30 s so a burst of uploads becomes one pass. Passes,
the route and nothing else share `run_lock`: a route call during a pass answers 409.

## Entry points

* **CLI**: `python scripts/backfill_citations.py [--apply] [--all] [--stale-days N] [--limit N]
  [--title-search] [--title-limit N] [--report PATH]` (dry run without `--apply`; the report holds ids,
  outcomes and counts, no titles).
* **Route** `POST /backfill/citations` (admin), body `{dry_run: true, limit (≤3000, default 500),
  stale_days, all, title_search, title_limit}`, answer `summarize_for_api` (counts, per source, errors,
  50 samples). `GET /backfill/citations`: `{papers, with_count, checked, last_pass, refresher}`.

## Privacy

Only DOIs and, with title search, titles of papers without a DOI leave the instance (to OpenAlex and
Semantic Scholar), with `ABSTRACT_BACKFILL_CONTACT` in the User-Agent and as OpenAlex `mailto` when set.
