"""POST /export/bibtex (the map selection's BibTeX) and the unchanged GET /export/bibtex."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from db.connection import get_driver
from routers import export
from services.auth import get_current_user, set_request_user
from tests.map_explorer_helpers import FakeGraph


@pytest.fixture
def graph():
    g = FakeGraph()
    for i in range(3):
        g.papers[f"open{i}"] = {"id": f"open{i}", "title": f"Open paper {i}", "year": 2024, "tags": [], "project": None, "doi": f"10.0/o{i}"}
    for i in range(2):
        g.papers[f"secret{i}"] = {"id": f"secret{i}", "title": f"Secret paper {i}", "year": 2023, "tags": [], "project": "px", "doi": None}
    g.members["px"] = {"alice"}
    return g


@pytest.fixture
async def client(graph):
    app = FastAPI()
    app.include_router(export.router)
    app.state.user = "alice"

    async def user():
        set_request_user(app.state.user)
        return app.state.user

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_driver] = lambda: graph
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    client.app_ = app
    async with client as c:
        yield c


async def test_members_get_every_listed_paper(client):
    r = await client.post("/export/bibtex", json={"ids": ["open1", "secret0", "open0", "unknown"]})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain") and "selection.bib" in r.headers["content-disposition"]
    text = r.text
    assert text.count("@article{") == 3
    assert "title  = {Open paper 0}" in text and "title  = {Secret paper 0}" in text
    assert "author = {Ada Example and Bob Sample}" in text and "year   = {2024}" in text
    assert "doi    = {10.0/o0}" in text and "journal = {Synthetic Venue}" in text
    assert text.index("Open paper 0") < text.index("Open paper 1")                 # ordered by title


async def test_hidden_papers_are_skipped_without_a_trace(client):
    client.app_.state.user = "bob"
    r = await client.post("/export/bibtex", json={"ids": ["secret0", "secret1", "open2", "does-not-exist"]})
    assert r.status_code == 200
    assert r.text.count("@article{") == 1 and "Open paper 2" in r.text
    assert "Secret" not in r.text and "secret" not in r.text.lower()
    only_hidden = await client.post("/export/bibtex", json={"ids": ["secret0"]})
    assert only_hidden.status_code == 200 and only_hidden.text == ""


async def test_ids_are_validated(client):
    for body in ({"ids": []}, {}, {"ids": ["x"] * 5001}, {"ids": "open0"}):
        assert (await client.post("/export/bibtex", json=body)).status_code == 422
    assert (await client.post("/export/bibtex", json={"ids": ["open0"] * 5000})).status_code == 200


async def test_the_existing_get_export_is_unchanged(client):
    r = await client.get("/export/bibtex")
    assert r.status_code == 200 and "filename=papers.bib" in r.headers["content-disposition"]
    expected = ["@article{open0,", "  title  = {Open paper 0},", "  author = {Ada Example},", "  year   = {2024},",
                "  doi    = {10.0/o0},", "}", ""]
    assert r.text.splitlines()[:7] == expected
    assert "journal" not in r.text                           # the all-papers export never carried the venue
