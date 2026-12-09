"""services/citation_counts.py: parsers, the source rules (arXiv takes the larger count, title check,
strict title search), what is written and when a paper is due again, the route and the CLI.
The database tests run against the test Neo4j (scripts/run_tests.sh); the web is httpx.MockTransport."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest

from services import abstract_backfill as ab
from services import citation_counts as cc

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


# ── fakes ─────────────────────────────────────────────────────────────────────


class Web:
    """``openalex`` / ``s2`` map a DOI to (title, count, year); ``match`` a query title to the same.
    A host in ``down`` answers 503."""

    def __init__(self):
        self.openalex: dict[str, tuple] = {}
        self.s2: dict[str, tuple] = {}
        self.match: dict[str, tuple] = {}
        self.down: set[str] = set()
        self.requests: list[httpx.Request] = []

    def http(self) -> ab.Http:
        client = httpx.Client(transport=httpx.MockTransport(self.handle))
        return ab.Http(client, sleep=lambda s: None, clock=lambda: 0.0)

    def to(self, host: str, path: str = "") -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == host and r.url.path.endswith(path)]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host in self.down:
            return httpx.Response(503, text="down")
        if host == "api.openalex.org":
            flt = request.url.params["filter"]
            dois = [d.removeprefix("https://doi.org/") for d in flt.removeprefix("doi:").split("|")]
            assert len(dois) <= 50
            return httpx.Response(200, json={"results": [
                {"id": "W", "doi": f"https://doi.org/{d}", "title": self.openalex[d][0],
                 "cited_by_count": self.openalex[d][1], "publication_year": self.openalex[d][2]}
                for d in dois if d in self.openalex]})
        if request.url.path.endswith("/search/match"):
            hit = self.match.get(request.url.params["query"])
            if not hit:
                return httpx.Response(404, json={"error": "Title match not found"})
            return httpx.Response(200, json={"data": [
                {"paperId": "x", "title": hit[0], "citationCount": hit[1], "year": hit[2], "matchScore": 99}]})
        ids = [i.removeprefix("DOI:") for i in json.loads(request.content)["ids"]]
        return httpx.Response(200, json=[
            {"paperId": "x", "title": self.s2[d][0], "citationCount": self.s2[d][1], "year": self.s2[d][2]}
            if d in self.s2 else None for d in ids])


@pytest.fixture
def driver():
    from db.connection import get_driver

    d = get_driver()
    try:
        d.verify_connectivity()
    except Exception:  # noqa: BLE001
        pytest.skip("needs the test Neo4j (scripts/run_tests.sh)")
    made: list[str] = []
    d.made = made
    yield d
    with d.session() as s:
        s.run("MATCH (p:Paper) WHERE p.id IN $ids DETACH DELETE p", ids=made).consume()


def make(driver, title, doi=None, year=2020, **props) -> str:
    pid = f"cc-test-{uuid.uuid4()}"
    with driver.session() as s:
        s.run("CREATE (p:Paper $props)",
              props={"id": pid, "title": title, "doi": doi, "year": year, **props}).consume()
    driver.made.append(pid)
    return pid


def node(driver, pid) -> dict:
    with driver.session() as s:
        return dict(s.run("MATCH (p:Paper {id: $id}) RETURN p", id=pid).single()["p"])


def go(driver, web, ids, **kw):
    kw.setdefault("now", lambda: NOW)
    return cc.run(driver, ids=ids, http=web.http(), s2_api_key="", openalex_api_key="", contact="", **kw)


def outcome(report, pid):
    return next(p for p in report["papers"] if p["id"] == pid)


# ── pure parts ────────────────────────────────────────────────────────────────


def test_parsers_read_counts_and_skip_junk():
    oa = cc.parse_openalex({"results": [
        {"doi": "https://doi.org/10.1234/A", "title": "T", "cited_by_count": 7, "publication_year": 2020},
        {"doi": None, "title": "no doi"}, "junk"]})
    assert oa == {"10.1234/a": cc.CountHit("T", 7, 2020)}
    s2 = cc.parse_s2_batch(["10.1234/a", "10.1234/b"], [None, {"title": "B", "citationCount": True}])
    assert s2 == {"10.1234/b": cc.CountHit("B", None, None)}          # a bool is no count
    assert cc.parse_s2_match({"data": []}) is None


def test_title_search_needs_strict_title_four_words_and_close_year():
    t = "Deep residual learning for image recognition"
    assert cc.title_search_ok(t, 2016, cc.CountHit("Deep Residual Learning for Image Recognition", 1, 2015))
    assert not cc.title_search_ok(t, 2016, cc.CountHit(t, 1, 2013))           # years too far apart
    assert not cc.title_search_ok(t, None, cc.CountHit(t, 1, 2016))           # no year: not trusted
    assert not cc.title_search_ok("Attention", 2017, cc.CountHit("Attention", 1, 2017))  # too short
    assert not cc.title_search_ok(t, 2016, cc.CountHit("Deep residual learning for speech recognition", 1, 2016))


def test_citations_per_year():
    assert cc.citations_per_year(1000, 2016, NOW) == 100.0
    assert cc.citations_per_year(30, 2026, NOW) == 30.0
    assert cc.citations_per_year(None, 2020, NOW) is None


# ── runs against the test database ────────────────────────────────────────────


def test_sources_titles_and_what_is_written(driver):
    web = Web()
    journal = make(driver, "A study of journal things", doi="10.1234/journal", year=2019)
    preprint = make(driver, "Attention is all you need", doi="10.48550/arXiv.1706.03762", year=2017)
    only_s2 = make(driver, "A paper only Semantic Scholar knows", doi="10.1234/s2only")
    wrong_doi = make(driver, "The paper we meant", doi="10.1234/wrong")
    no_doi = make(driver, "Deep residual learning for image recognition", year=2016)
    short = make(driver, "Notes", year=2016)
    book = make(driver, "A long title of a book about things", year=2016, document_type="book")
    web.openalex = {"10.1234/journal": ("A Study of Journal Things", 120, 2019),
                    "10.48550/arxiv.1706.03762": ("Attention Is All You Need", 100, 2017),
                    "10.1234/wrong": ("Something else entirely", 5, 2020)}
    web.s2 = {"10.48550/arxiv.1706.03762": ("Attention is All you Need", 200, 2017),
              "10.1234/s2only": ("A paper only Semantic Scholar knows", 3, 2020)}
    web.match = {"Deep residual learning for image recognition":
                 ("Deep Residual Learning for Image Recognition", 9000, 2015)}
    ids = [journal, preprint, only_s2, wrong_doi, no_doi, short, book]

    dry = go(driver, web, ids, title_search=True)
    assert outcome(dry, journal) == {"id": journal, "outcome": "updated", "source": "openalex",
                                     "count": 120, "previous": None}
    assert (outcome(dry, preprint)["source"], outcome(dry, preprint)["count"]) == ("semanticscholar", 200)
    assert outcome(dry, only_s2)["count"] == 3
    assert outcome(dry, wrong_doi)["outcome"] == "title_mismatch"
    assert outcome(dry, no_doi)["count"] == 9000
    assert outcome(dry, short)["outcome"] == outcome(dry, book)["outcome"] == "not_searchable"
    assert "citation_count" not in node(driver, journal)                    # dry run writes nothing
    # S2 batch was asked only for the arXiv DOI and the one OpenAlex lacked (and the wrong one)
    asked = json.loads(web.to("api.semanticscholar.org", "/batch")[0].content)["ids"]
    assert "DOI:10.1234/journal" not in asked and "DOI:10.48550/arxiv.1706.03762" in asked

    applied = go(driver, web, ids, dry_run=False, title_search=True)
    assert applied["counts"]["updated"] == 4
    n = node(driver, journal)
    assert (n["citation_count"], n["citation_count_source"]) == (120, "openalex")
    assert n["citation_count_updated_at"] == n["citation_count_checked_at"] == NOW.isoformat()
    assert "updated_at" not in n                                             # the "recently updated" sort is left alone
    m = node(driver, wrong_doi)
    assert "citation_count" not in m and m["citation_count_checked_at"] == NOW.isoformat()

    # checked papers are not due again until the count is stale
    again = go(driver, web, ids, dry_run=False, title_search=True)
    assert again["counts"]["selected"] == 0
    later = go(driver, web, ids, title_search=True, now=lambda: NOW + timedelta(days=31))
    assert later["counts"]["selected"] == len(ids)
    assert outcome(later, journal)["outcome"] == "unchanged"


def test_a_failed_lookup_is_retried_and_a_partial_count_kept(driver):
    web = Web()
    preprint = make(driver, "A preprint about things", doi="10.48550/arXiv.2401.00001")
    journal = make(driver, "A journal paper about things", doi="10.1234/j2")
    web.openalex = {"10.48550/arxiv.2401.00001": ("A preprint about things", 4, 2024)}
    web.down = {"api.semanticscholar.org"}

    r = go(driver, web, [preprint, journal], dry_run=False)
    assert outcome(r, preprint)["count"] == 4                      # OpenAlex's count is written ...
    p = node(driver, preprint)
    assert p["citation_count"] == 4 and "citation_count_checked_at" not in p   # ... but retried
    assert outcome(r, journal)["outcome"] == "lookup_failed"
    assert "citation_count_checked_at" not in node(driver, journal)
    assert r["per_source"]["semanticscholar"]["disabled"] is False and r["errors"]

    web.down = set()
    web.s2 = {"10.48550/arxiv.2401.00001": ("A preprint about things", 11, 2024)}
    r2 = go(driver, web, [preprint, journal], dry_run=False)
    assert r2["counts"]["selected"] == 2
    assert node(driver, preprint)["citation_count"] == 11
    assert outcome(r2, journal)["outcome"] == "not_found"
    assert node(driver, journal)["citation_count_checked_at"] == NOW.isoformat()


def test_title_limit_defers_the_rest(driver):
    web = Web()
    a = make(driver, "First paper with a long title", year=2020)
    b = make(driver, "Second paper with a long title", year=2020)
    r = go(driver, web, [a, b], dry_run=False, title_search=True, title_limit=1)
    assert sorted(p["outcome"] for p in r["papers"]) == ["deferred", "not_found"]
    deferred = next(p["id"] for p in r["papers"] if p["outcome"] == "deferred")
    assert "citation_count_checked_at" not in node(driver, deferred)
    assert len(web.to("api.semanticscholar.org", "/search/match")) == 1


def test_title_search_stops_at_the_first_failure_and_doi_counts_are_kept(driver):
    web = Web()
    doi_paper = make(driver, "A journal paper with a count", doi="10.1234/kept")
    first = make(driver, "First paper with a long title", year=2020)
    second = make(driver, "Second paper with a long title", year=2020)
    web.openalex = {"10.1234/kept": ("A journal paper with a count", 8, 2020)}

    def handle(request, _orig=web.handle):
        if request.url.path.endswith("/search/match"):
            web.requests.append(request)
            return httpx.Response(429, text="slow down")
        return _orig(request)

    web.handle = handle
    r = go(driver, web, [doi_paper, first, second], dry_run=False, title_search=True)
    assert node(driver, doi_paper)["citation_count"] == 8
    titles = sorted(outcome(r, pid)["outcome"] for pid in (first, second))
    assert titles == ["deferred", "lookup_failed"]
    assert not any("citation_count_checked_at" in node(driver, pid) for pid in (first, second))
    assert any("title search stopped" in e["message"] for e in r["errors"])


def test_stats_and_summary(driver):
    web = Web()
    pid = make(driver, "Counted paper about things", doi="10.1234/st")
    web.openalex = {"10.1234/st": ("Counted paper about things", 2, 2020)}
    report = go(driver, web, [pid], dry_run=False)
    s = cc.stats(driver)
    assert s["with_count"] >= 1 and s["checked"] >= 1 and s["papers"] >= s["with_count"]
    summary = cc.summarize_for_api(report)
    assert "papers" not in summary and summary["samples"] == [{"id": pid, "outcome": "updated", "count": 2}]


def test_create_paper_nudges_the_refresher(driver):
    from db.queries.papers import create_paper

    cc._wake.clear()
    p = create_paper(driver, {"title": "Nudged"})
    driver.made.append(p["id"])
    assert cc._wake.is_set()


def test_refresher_is_off_in_tests():
    assert cc.enabled() is False
    cc.start_background()
    assert cc._thread is None


# ── route and CLI ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_route_is_admin_only_and_dry_by_default():
    from httpx import ASGITransport, AsyncClient

    from main import app
    from services.auth import create_access_token

    headers = {"Authorization": f"Bearer {create_access_token({'sub': 'someone'})}"}
    fake = {"dry_run": True, "counts": {"selected": 0}, "papers": []}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.post("/backfill/citations")).status_code == 401
        with patch("db.queries.users.is_user_admin", return_value=False):
            assert (await c.post("/backfill/citations", headers=headers)).status_code == 403
        with patch("db.queries.users.is_user_admin", return_value=True), \
                patch("routers.backfill.get_driver"), patch.object(cc, "run", return_value=fake) as run:
            r = await c.post("/backfill/citations", headers=headers, json={})
            assert r.status_code == 200 and r.json()["samples"] == []
            assert run.call_args.kwargs["dry_run"] is True and run.call_args.kwargs["limit"] == 500
            cc.run_lock.acquire()
            try:
                assert (await c.post("/backfill/citations", headers=headers)).status_code == 409
            finally:
                cc.run_lock.release()


def test_cli_is_a_dry_run_unless_apply(capsys, tmp_path):
    from scripts import backfill_citations as cli

    fake = {"dry_run": True, "counts": {"selected": 1, "updated": 1, "errors": 0},
            "per_source": {}, "errors": [], "papers": [{"id": "x"}]}
    with patch.object(cc, "run", return_value=fake) as run:
        assert cli.main(["--report", str(tmp_path / "r.json")], driver=object()) == 0
    assert run.call_args.kwargs["dry_run"] is True
    assert json.loads((tmp_path / "r.json").read_text())["papers"] == [{"id": "x"}]
    assert '"updated": 1' in capsys.readouterr().out
    with patch.object(cc, "run", return_value=fake) as run:
        cli.main(["--apply", "--all", "--title-search"], driver=object())
    kw = run.call_args.kwargs
    assert kw["dry_run"] is False and kw["all_papers"] is True and kw["title_search"] is True
