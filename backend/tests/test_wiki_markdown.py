"""Wiki markdown helpers and plan normalisation: pure functions, no Neo4j, no model."""
from __future__ import annotations

import io
import zipfile

from services.wiki import markdown as wm
from services.wiki.pipeline import normalise_plan


def test_slugify():
    assert wm.slugify("Classifier-Free Guidance") == "classifier-free-guidance"
    assert wm.slugify("  Score matching (DSM)! ") == "score-matching-dsm"
    assert wm.slugify("") == "page"


def test_short_cite():
    assert wm.short_cite({"authors": ["Jonathan Ho", "Ajay Jain", "Pieter Abbeel"], "year": 2020}) == "Ho et al. 2020"
    assert wm.short_cite({"authors": ["Yang Song", "Stefano Ermon"], "year": 2019}) == "Song & Ermon 2019"
    assert wm.short_cite({"authors": ["Ada Lovelace"]}) == "Lovelace"
    assert wm.short_cite({"title": "A [bracketed] title", "year": 2001}) == "A (bracketed) title 2001"


def test_citations_round_trip():
    cites = wm.Citations()
    stored = "DDPM adds noise [Ho et al. 2020](/paper/p-1). Scores [Song 2019](/paper/p-2)."
    labelled = cites.to_labels(stored)
    assert labelled == "DDPM adds noise [P1]. Scores [P2]."
    new_label = cites.label("p-3", "Karras et al. 2022")
    reply = f"DDPM adds noise [P1]. Scores [P2, {new_label}]. Unknown [P9]."
    md, cited = cites.to_links(reply)
    assert "[Ho et al. 2020](/paper/p-1)" in md
    assert "[Song 2019](/paper/p-2); [Karras et al. 2022](/paper/p-3)" in md
    assert "P9" not in md and md.endswith("Unknown.")
    assert cited == ["p-1", "p-2", "p-3"]
    assert wm.cited_ids(md) == cited


def test_wikilinks_are_normalised_to_slugs():
    md = wm.normalise_wikilinks("See [[Score Matching]] and [[ddpm|the DDPM paper]] and [[overview]].")
    assert md == "See [[score-matching|Score Matching]] and [[ddpm|the DDPM paper]] and [[overview]]."
    assert wm.wikilinks(md) == ["score-matching", "ddpm", "overview"]


def test_clean_body_drops_fence_and_title():
    assert wm.clean_body("```markdown\n# Title\n\nBody text\n```") == "Body text"
    assert wm.clean_body("## Section\nText") == "## Section\nText"
    assert wm.clean_body("## Photonic Computing: Overview\n\nText", "Photonic_computing: overview") == "Text"


def test_render_index_lists_pages():
    pages = [
        {"slug": "overview", "kind": "overview", "title": "Overview", "summary": "The field."},
        {"slug": "score-matching", "kind": "concept", "title": "Score matching", "summary": "Learning gradients."},
        {"slug": "ddpm", "kind": "concept", "title": "DDPM", "summary": ""},
        {"slug": "log", "kind": "log", "title": "Log"},
    ]
    md = wm.render_index("Diffusion", pages, 12, "2026-11-29T10:00:00+00:00")
    assert "compiled by the LLM from 12 papers" in md
    assert "- [[overview|Overview]]: The field." in md
    assert md.index("[[ddpm|DDPM]]") < md.index("[[score-matching|Score matching]]: Learning gradients.")
    assert "[[log|Log]]" in md


def test_log_newest_first_and_capped():
    first = wm.log_entry("2026-11-01T09:00:00", "Added 1 paper", [{"id": "p1", "title": "A", "year": 2020}], [])
    second = wm.log_entry("2026-11-02T09:00:00", "Filed in a chat answer: X", [],
                          [{"slug": "ddpm", "title": "DDPM", "new": True}])
    log = wm.prepend_log(wm.prepend_log("", first), second)
    assert log.index("2026-11-02 09:00") < log.index("2026-11-01 09:00")
    assert "[A](/paper/p1) (2020)" in log and "[[ddpm|DDPM]] (new)" in log
    assert wm.prepend_log(log, second, limit=2).count("## ") == 2


def test_vault_zip():
    pages = [
        {"slug": "index", "kind": "index", "title": "Index", "markdown": "[[overview]]"},
        {"slug": "ddpm", "kind": "concept", "title": "DDPM", "summary": "Denoising.", "source_count": 1,
         "markdown": "Noise [Ho 2020](/paper/p-1).", "human_edited_at": "2026-11-29"},
    ]
    data = wm.vault_zip("Diffusion Models", pages, "http://localhost:8080/")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        assert names == ["diffusion-models-wiki/index.md", "diffusion-models-wiki/concepts/ddpm.md"]
        note = zf.read("diffusion-models-wiki/concepts/ddpm.md").decode()
    assert note.startswith('---\ntitle: "DDPM"\nkind: concept')
    assert "human_edited: 2026-11-29" in note
    assert "# DDPM\n\nNoise [Ho 2020](http://localhost:8080/paper/p-1)." in note


def test_normalise_plan():
    existing = {
        "score-matching": {"slug": "score-matching", "kind": "concept", "title": "Score matching"},
        "overview": {"slug": "overview", "kind": "overview", "title": "Overview"},
    }
    data = {"pages": [
        {"slug": "", "title": "Score Matching", "summary": "s", "sources": ["P1", "P7"]},  # title hits existing
        {"slug": "overview", "title": "Overview", "sources": ["P1"]},                    # reserved
        {"slug": "", "title": "Classifier-free guidance", "sources": ["p2"]},             # lower-case label
        {"slug": "", "title": "No sources", "sources": ["P9"]},                           # unknown label only
        {"slug": "", "title": "Score matching", "sources": ["P2"]},                       # duplicate
        {"slug": "", "title": "Fourth", "sources": ["P1"]},
    ]}
    plan = normalise_plan(data, existing, {"P1", "P2"}, limit=2)
    assert [(p["slug"], p["new"], p["labels"]) for p in plan] == [
        ("score-matching", False, ["P1"]),
        ("classifier-free-guidance", True, ["P2"]),
    ]
