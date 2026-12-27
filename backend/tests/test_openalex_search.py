"""openalex_search (services/openalex_search.py, MCP tool in tools/openalex_tools.py).

HTTP and the library lookup are mocked: no network, no Neo4j.
"""
import asyncio
import json

import pytest
import requests

from services import openalex_search as oa

WORKS = [
    {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.5555/oa-test.1",
     "display_name": "Held &amp; read", "publication_year": 2023, "cited_by_count": 7,
     "authorships": [{"author": {"display_name": f"Author {i}"}} for i in range(12)],
     "open_access": {"oa_url": "https://example.org/a.pdf"}},
    {"id": "https://openalex.org/W2", "doi": None, "display_name": "Not held",
     "publication_year": 2024, "cited_by_count": 0, "authorships": [], "open_access": None},
]


class _Resp:
    def __init__(self, code=200, results=WORKS):
        self.status_code, self.results = code, results

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)

    def json(self):
        return {"results": self.results, "meta": {"count": len(self.results)}}


@pytest.fixture
def http(monkeypatch):
    """Records the requests; the library holds the first work only."""
    calls = {"get": [], "lookup": []}
    calls["response"] = _Resp()

    def get(url, params=None, timeout=None):
        calls["get"].append((url, params))
        return calls["response"]

    def lookup(driver, dois, titles, url_base=""):
        calls["lookup"].append((dois, titles))
        held = {"id": "p1", "url": "u/paper/p1", "reference_stub": False, "title": "Held & read"}
        return {"items": [{"match": [held, held]}, {"match": None}]}

    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr(oa.requests, "get", get)
    monkeypatch.setattr(oa, "lookup", lookup)
    monkeypatch.setattr(oa, "get_driver", lambda: None)
    return calls


def test_search_returns_records_marked_with_library_membership(http):
    res = oa.search("  local learning coefficient ")
    url, params = http["get"][0]
    assert url == "https://api.openalex.org/works"
    assert params["search"] == "local learning coefficient" and params["per_page"] == 10
    assert "filter" not in params and "api_key" not in params
    assert http["lookup"] == [(["10.5555/oa-test.1", ""], ["Held & read", "Not held"])]
    held, new = res["works"]
    assert res["total"] == 2
    assert held == {"title": "Held & read", "authors": [f"Author {i}" for i in range(8)],
                    "author_count": 12, "year": 2023, "doi": "10.5555/oa-test.1",
                    "openalex_id": "W1", "citations": 7,
                    "open_access_url": "https://example.org/a.pdf", "in_library": True,
                    "library": {"id": "p1", "url": "u/paper/p1", "reference_stub": False}}
    assert new["in_library"] is False and "library" not in new
    assert new["doi"] is None and new["open_access_url"] is None


def test_year_limit_and_key_reach_the_request(http, monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "k")
    http["response"] = _Resp(results=[])
    assert oa.search("x", year="2020-2024", limit=3)["works"] == []
    params = http["get"][0][1]
    assert params["filter"] == "publication_year:2020-2024"
    assert params["per_page"] == 3 and params["api_key"] == "k"
    assert http["lookup"] == []


@pytest.mark.parametrize("kw", [
    {"query": " "}, {"query": "x", "limit": 0}, {"query": "x", "limit": 51},
    {"query": "x", "year": "2020,type:book"},
])
def test_bad_arguments_send_nothing(http, kw):
    with pytest.raises(ValueError):
        oa.search(**kw)
    assert http["get"] == []


def test_http_error_hides_the_request_url(http):
    http["response"] = _Resp(429)
    with pytest.raises(RuntimeError, match=r"^OpenAlex request failed \(429\)$"):
        oa.search("x")


def test_tool_is_registered(http):
    from mcp_server import mcp

    res = asyncio.run(mcp.call_tool("openalex_search", {"query": "x", "limit": 2}))
    blocks = res[0] if isinstance(res, tuple) else res
    assert json.loads(blocks[0].text)["works"][0]["in_library"] is True
