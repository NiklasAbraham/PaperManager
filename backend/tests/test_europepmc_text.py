"""Full text from Europe PMC (services/europepmc_text.py, MCP tool in tools/europepmc_tools.py).

HTTP and the database are mocked: no network, no Neo4j.
"""
import asyncio

import pytest
import requests

import db.queries.papers
from services import europepmc_text as epmc

LONG = "A measured sentence about the method. " * 80
JATS = f"""<?xml version="1.0"?>
<article xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:mml="http://www.w3.org/1998/Math/MathML">
 <front><article-meta>
  <title-group><article-title>Folding a <italic>test</italic> protein</article-title></title-group>
  <abstract><p>The abstract.</p></abstract>
  <abstract abstract-type="teaser"><p>A teaser.</p></abstract>
 </article-meta></front>
 <body>
  <sec><label>1</label><title>Methods</title>
   <p>{LONG}We follow <xref>[1]</xref> with <inline-formula><alternatives><tex-math>$x^2$</tex-math>
      <mml:math><mml:mi>DUPLICATE</mml:mi></mml:math></alternatives></inline-formula>.
    <fig><object-id>10.5555/fig.1</object-id><label>Figure 1</label><caption><p>The setup.</p></caption>
    <graphic xlink:href="g1"/></fig></p>
   <list><list-item><p>first item</p></list-item></list>
   <p>The loss is<disp-formula><label>4</label><alternatives><tex-math>\\documentclass{{minimal}}\\begin{{document}}$$L={{{{{{{{\\mathcal{{L}}}}}}}}}}$$\\end{{document}}</tex-math></alternatives></disp-formula>where L is small.</p>
   <p>See <list><list-item><p>nested <italic>item</italic></p></list-item></list></p>
   <table-wrap><label>Table 1</label><table><tr><td>a</td><td>1.5</td></tr></table></table-wrap>
  </sec>
  <ref-list><title>References</title>
   <ref><label>1</label><element-citation><person-group><name><surname>Roe</surname></name></person-group>
     <article-title>Earlier work</article-title><year>2020</year></element-citation></ref>
   <ref><label>2</label><mixed-citation>Doe, J. On <inline-formula><tex-math>\\documentclass{{minimal}}\\begin{{document}}$x$\\end{{document}}</tex-math></inline-formula>-dynamics. (2021).</mixed-citation></ref>
  </ref-list>
 </body>
 <back><ack><p>We thank the reviewers.</p></ack></back>
</article>""".encode()


def test_jats_becomes_readable_text():
    text, has_body = epmc.jats_to_text(JATS)
    assert has_body
    parts = text.split("\n\n")
    assert parts[:4] == ["Folding a test protein", "Abstract", "The abstract.", "Methods"]
    assert "We follow [1] with $x^2$." in text
    assert "Figure 1. The setup." in parts and "- first item" in parts and "Table 1\na\t1.5" in parts
    assert "References" in parts and "1 Roe Earlier work 2020\n2 Doe, J. On $x$-dynamics. (2021)." in parts
    assert parts[-1] == "We thank the reviewers."
    assert "teaser" not in text and "DUPLICATE" not in text and "10.5555/fig.1" not in text


def test_display_formulas_stay_in_the_sentence_without_brace_stacks():
    text, _ = epmc.jats_to_text(JATS)
    assert "The loss is $$L={\\mathcal{L}}$$ (4) where L is small." in text
    assert "documentclass" not in text and "- nested item" in text


def test_unpad_keeps_meaningful_braces():
    assert epmc._unpad(r"{{{x}}}_{{{i}}{j}} \{{a}\}") == r"{x}_{{i}{j}} \{{a}\}"


def test_external_entities_are_not_read(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("TOPSECRET")
    xml = (f'<!DOCTYPE article [<!ENTITY x SYSTEM "file://{secret}">]>'
           "<article><body><p>before &x; after</p></body></article>").encode()
    assert "TOPSECRET" not in epmc.jats_to_text(xml)[0]


def test_unreadable_xml_is_a_value_error():
    with pytest.raises(ValueError):
        epmc.jats_to_text(b"<article><body>")


@pytest.mark.parametrize("record, expected", [
    ({"isOpenAccess": "Y", "inEPMC": "Y", "pmcid": "PMC1"}, "PMC1"),
    ({"isOpenAccess": "Y", "inEPMC": "Y", "fullTextIdList": {"fullTextId": ["PPR2"]}}, "PPR2"),
    ({"isOpenAccess": "N", "inEPMC": "Y", "pmcid": "PMC3"}, None),
    ({"isOpenAccess": "Y", "inEPMC": "N"}, None),
])
def test_full_text_id(record, expected):
    assert epmc.full_text_id(record) == expected


class _Resp:
    def __init__(self, code=200, body=None, content=b""):
        self.status_code, self._body, self.content = code, body, content

    def json(self):
        return self._body


class _Driver:
    def __init__(self, written=True):
        self.writes, self.written = [], written

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        self.writes.append((query, params))
        return self

    def single(self):
        return {"id": "p1"} if self.written else None


RECORD = {"doi": "10.5555/Fold.1", "title": "Folding a test protein.", "isOpenAccess": "Y",
          "inEPMC": "Y", "pmcid": "PMC9", "license": "cc by"}


@pytest.fixture
def world(monkeypatch):
    """One paper without text; Europe PMC knows it and has its XML."""
    state = {"paper": {"id": "p1", "title": "Folding a test protein", "doi": "10.5555/fold.1"},
             "record": dict(RECORD), "xml": _Resp(content=JATS), "urls": []}

    def get(url, params=None, timeout=None, headers=None):
        state["urls"].append(url)
        if url.endswith("/search"):
            return _Resp(body={"resultList": {"result": [state["record"]]}})
        return state["xml"]

    monkeypatch.setattr(epmc.requests, "get", get)
    monkeypatch.setattr(epmc.time, "sleep", lambda s: None)
    monkeypatch.setattr(db.queries.papers, "get_paper", lambda d, i: state["paper"])
    return state


def test_text_is_written_with_where_it_came_from(world):
    driver = _Driver()
    res = epmc.fetch(driver, "p1")
    assert res["status"] == "added" and res["source_id"] == "PMC9" and res["chars"] > 2000
    (query, params), = driver.writes
    assert "p.drive_file_id IS NULL" in query and "trim(p.raw_text) = ''" in query
    assert params["source_id"] == "PMC9" and params["license"] == "cc by"
    assert params["text"].startswith("Folding a test protein")


def test_dry_run_writes_nothing(world):
    driver = _Driver()
    assert epmc.fetch(driver, "p1", dry_run=True)["status"] == "would_add"
    assert driver.writes == []


@pytest.mark.parametrize("change, status", [
    ({"raw_text": "already here"}, "has_text"),
    ({"drive_file_id": "file1"}, "has_pdf"),
    ({"doi": ""}, "no_doi"),
    ({"title": "Something else entirely"}, "title_mismatch"),
    ({"doi": "10.5555/other"}, "not_found"),
])
def test_papers_that_are_left_alone(world, change, status):
    world["paper"].update(change)
    driver = _Driver()
    assert epmc.fetch(driver, "p1")["status"] == status
    assert driver.writes == []


def test_closed_article_and_front_matter_only(world):
    world["record"]["isOpenAccess"] = "N"
    assert epmc.fetch(_Driver(), "p1")["status"] == "not_open"
    world["record"]["isOpenAccess"] = "Y"
    world["xml"] = _Resp(content=b"<article><front/></article>")
    assert epmc.fetch(_Driver(), "p1")["status"] == "no_body"


def test_a_service_that_does_not_answer_is_retried_then_reported(world, monkeypatch):
    calls = []

    def get(url, **kw):
        calls.append(url)
        raise requests.Timeout()

    monkeypatch.setattr(epmc.requests, "get", get)
    res = epmc.fetch(_Driver(), "p1")
    assert res["status"] == "error" and "Timeout" in res["error"] and len(calls) == 2


def test_tool_is_registered_and_bounded():
    from mcp_server import mcp

    def call(**kw):
        res = asyncio.run(mcp.call_tool("europepmc_full_text", kw))
        blocks = res[0] if isinstance(res, tuple) else res
        return blocks[0].text

    assert "Give 1–20" in call(paper_ids=[])
    assert "Give 1–20" in call(paper_ids=[str(i) for i in range(21)])
