"""Wiki pipeline: compile papers, keep hand edits, file answers in, cancel and fail, with the
query layer, the evidence and the model replaced (no Neo4j, no network)."""
from __future__ import annotations

import contextlib
import json
import threading

import pytest

from db.queries import projects as project_queries
from db.queries import wiki as q
from services.reports import llm, retrieval
from services.wiki import pipeline

PID = "proj-1"
PAPERS = {
    "p-1": {"id": "p-1", "title": "Denoising Diffusion Probabilistic Models", "year": 2020,
            "authors": ["Jonathan Ho", "Ajay Jain", "Pieter Abbeel"], "summary": "Diffusion as denoising.",
            "claims": ["Beats GANs on FID"], "highlights": []},
    "p-2": {"id": "p-2", "title": "Score-Based Generative Modeling", "year": 2021,
            "authors": ["Yang Song"], "summary": "Scores and SDEs.", "claims": [], "highlights": []},
}


class FakeWiki:
    """In-memory stand-in for the parts of db.queries.wiki the pipeline uses."""

    def __init__(self) -> None:
        self.wiki = {"status": "queued", "owner": "alice", "model": "fast", "ingested": 0, "inbox": 0}
        self.pages: dict[str, dict] = {}
        self.ingested: list[str] = []
        self.project_papers = ["p-1", "p-2"]
        self.inbox: list[dict] = []
        self.resets = 0

    def install(self, monkeypatch) -> "FakeWiki":
        for name in ("get_wiki set_state pages_with_markdown save_page pending_papers mark_ingested "
                     "next_inbox delete_inbox reset_for_rebuild relink_all").split():
            monkeypatch.setattr(q, name, getattr(self, name))
        return self

    def get_wiki(self, driver, pid):
        return {**self.wiki, "ingested": len(self.ingested), "inbox": len(self.inbox)} if self.wiki else None

    def set_state(self, driver, pid, **fields):
        self.wiki.update(fields)

    def pages_with_markdown(self, driver, pid):
        return [dict(p) for p in self.pages.values()]

    def save_page(self, driver, pid, page, *, cited_ids, link_slugs, edited_by=None):
        old = self.pages.get(page["slug"], {})
        self.pages[page["slug"]] = {**old, **page, "cited": cited_ids, "links": link_slugs}

    def pending_papers(self, driver, pid, ready_before=None):
        return [p for p in self.project_papers if p not in self.ingested]

    def mark_ingested(self, driver, pid, ids):
        self.ingested += [i for i in ids if i not in self.ingested]

    def next_inbox(self, driver, pid):
        return self.inbox[0] if self.inbox else None

    def delete_inbox(self, driver, item_id):
        self.inbox = [i for i in self.inbox if i["id"] != item_id]

    def reset_for_rebuild(self, driver, pid):
        self.resets += 1
        self.pages = {s: p for s, p in self.pages.items() if p.get("human_edited_at") or p["kind"] == "log"}
        self.ingested = []
        return 0

    def relink_all(self, driver, pid, links):
        pass


class FakeModel:
    """Plans one concept page per call; writes pages that cite every label it was given."""

    def __init__(self, fail: bool = False) -> None:
        self.prompts: list[str] = []
        self.fail = fail

    def __call__(self, messages, *, model, max_tokens, json_mode=False):
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("provider down")
        if json_mode:
            labels = sorted(set(__import__("re").findall(r"\[(P\d+|A)\]", prompt.split("The wiki's pages now")[0])))
            return json.dumps({"pages": [{"slug": "", "title": "Diffusion models", "summary": "Denoising generative models.",
                                          "sources": labels}]})
        sources = prompt.split("New material to work in:")[1]
        labels = sorted(set(__import__("re").findall(r"\[(P\d+)\]", sources)))
        return "## What it is\n\nA claim [" + ", ".join(labels) + "]. See [[Overview]]."


@pytest.fixture()
def env(monkeypatch):
    fake = FakeWiki().install(monkeypatch)
    model = FakeModel()
    monkeypatch.setattr(llm, "complete", model)
    monkeypatch.setattr(retrieval, "fetch_evidence", lambda driver, ids: {i: PAPERS[i] for i in ids if i in PAPERS})
    monkeypatch.setattr(project_queries, "get_project", lambda driver, pid: {"id": pid, "name": "Diffusion"})
    monkeypatch.setattr(pipeline, "usage_context", lambda **kw: contextlib.nullcontext())
    import db.queries.concept_map as cm

    monkeypatch.setattr(cm, "project_vocabulary", lambda driver, pid, limit=250: ["diffusion model"])
    return fake, model


def test_build_compiles_papers_into_pages(env):
    fake, model = env
    pipeline.run_wiki(PID, driver=object())
    assert fake.wiki["status"] == "done" and fake.wiki["progress"] == 100
    assert fake.ingested == ["p-1", "p-2"]
    assert set(fake.pages) == {"diffusion-models", "overview", "log", "index"}
    concept = fake.pages["diffusion-models"]
    assert "[Ho et al. 2020](/paper/p-1); [Song 2021](/paper/p-2)" in concept["markdown"]
    assert concept["cited"] == ["p-1", "p-2"] and concept["links"] == ["overview"]
    assert fake.pages["overview"]["kind"] == "overview"
    assert "Added 2 papers" in fake.pages["log"]["markdown"]
    assert "[[diffusion-models|Diffusion models]]" in fake.pages["index"]["markdown"]
    assert "diffusion model" in model.prompts[0]  # concept map vocabulary offered to the plan
    assert all("/paper/" not in p for p in model.prompts)  # the model only ever sees labels


def test_second_run_updates_and_keeps_hand_edits(env):
    fake, model = env
    fake.project_papers = ["p-1"]
    pipeline.run_wiki(PID, driver=object())
    fake.pages["diffusion-models"]["human_edited_at"] = "2026-11-29T12:00:00+00:00"
    fake.project_papers = ["p-1", "p-2"]
    model.prompts.clear()
    pipeline.run_wiki(PID, driver=object())
    page_prompt = next(p for p in model.prompts if "Write the page “Diffusion models”" in p)
    assert "A person edited this page by hand (last on 2026-11-29)" in page_prompt
    # the new paper is P1 in this run, so the stored citation of p-1 comes back as P2
    assert "<current>\n## What it is\n\nA claim [P2]." in page_prompt
    assert fake.ingested == ["p-1", "p-2"]


def test_filed_answer_goes_into_pages(env):
    fake, model = env
    fake.project_papers = []
    fake.inbox = [{"id": "i1", "title": "How does guidance work?", "origin": "chat",
                   "markdown": "Guidance trades diversity for quality [Ho et al. 2020](/paper/p-1)."}]
    pipeline.run_wiki(PID, driver=object())
    assert fake.inbox == [] and fake.wiki["status"] == "done"
    page = fake.pages["diffusion-models"]
    assert page["cited"] == ["p-1"] and "[A]" not in page["markdown"]
    assert "Filed in a chat answer: How does guidance work?" in fake.pages["log"]["markdown"]
    assert "overview" not in fake.pages  # filing an answer does not rewrite the overview


def test_rebuild_resets_first(env):
    fake, _ = env
    pipeline.run_wiki(PID, driver=object())
    pipeline.run_wiki(PID, rebuild=True, driver=object())
    assert fake.resets == 1 and fake.ingested == ["p-1", "p-2"] and fake.wiki["status"] == "done"


def test_cancel_stops_before_the_next_step(env):
    fake, model = env
    event = threading.Event()
    event.set()
    pipeline.run_wiki(PID, driver=object(), cancel_event=event)
    assert fake.wiki["status"] == "cancelled" and model.prompts == [] and fake.ingested == []


def test_failure_is_recorded(env, monkeypatch):
    fake, _ = env
    monkeypatch.setattr(llm, "complete", FakeModel(fail=True))
    pipeline.run_wiki(PID, driver=object())
    assert fake.wiki["status"] == "failed" and "provider down" in fake.wiki["error"]
    assert fake.ingested == []
