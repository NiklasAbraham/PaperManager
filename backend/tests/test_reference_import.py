"""Background reference import: id mapping and job bookkeeping."""
from unittest.mock import patch

from services import reference_import as ri


def test_entry_for_maps_arxiv_doi_biorxiv_and_urls():
    assert ri.entry_for("arXiv:2301.01234", None) == {"arxiv": "2301.01234"}
    assert ri.entry_for("10.48550/arXiv.2301.01234v2", None) == {"arxiv": "2301.01234"}
    assert ri.entry_for("2301.01234", None) == {"arxiv": "2301.01234"}
    assert ri.entry_for("10.1101/2023.01.01.522", None) == {"biorxiv": "10.1101/2023.01.01.522"}
    assert ri.entry_for("10.1038/nature14539", None) == {"doi": "10.1038/nature14539"}
    assert ri.entry_for(None, "https://doi.org/10.1038/nature14539") == {"doi": "10.1038/nature14539"}
    assert ri.entry_for(None, "https://arxiv.org/abs/1706.03762") == {"arxiv": "1706.03762"}
    assert ri.entry_for(None, "https://arxiv.org/abs/1706.03762v5") == {"arxiv": "1706.03762"}
    assert ri.entry_for(None, "http://arxiv.org/pdf/1706.03762v2.pdf") == {"arxiv": "1706.03762"}
    assert ri.entry_for(None, "https://www.arxiv.org/abs/2301.01234") == {"arxiv": "2301.01234"}
    assert ri.entry_for(None, "https://example.org/paper.pdf") == {"pdf_url": "https://example.org/paper.pdf"}
    assert ri.entry_for(None, "https://openreview.net/forum?id=abc") is None


def test_start_job_reuses_active_job_for_same_stub():
    ri._jobs.clear()
    with patch.object(ri._executor, "submit") as submit:
        a = ri.start_job(stub_id="s1", source_paper_id="p", doi="10.1/x", url=None, title="T", user_name=None)
        b = ri.start_job(stub_id="s1", source_paper_id="p", doi="10.1/x", url=None, title="T", user_name=None)
    assert a["id"] == b["id"]
    assert submit.call_count == 1
    jobs = ri.list_jobs("p")
    assert [j["id"] for j in jobs] == [a["id"]]
    assert all(not k.startswith("_") for k in jobs[0])
    assert ri.list_jobs("other") == []
    ri._jobs.clear()


def _run_self_pull(paper: dict, fetched: tuple):
    """Run one self-pull job synchronously with the network and Neo4j patched out."""
    ri._jobs.clear()
    with patch.object(ri._executor, "submit"):
        job = ri.start_job(stub_id=paper["id"], source_paper_id=None, doi=paper.get("doi"), url=None,
                           title=paper.get("title"), user_name=None, self_pull=True)
    with patch("db.connection.get_driver"), \
         patch("db.queries.papers.get_paper", return_value=paper), \
         patch("db.queries.tags.tag_paper") as tag, \
         patch("services.pdf_import.fetch_pdf", return_value=fetched), \
         patch("services.pdf_import.regenerate_summary"), \
         patch("services.pdf_import.api_headers", return_value={}), \
         patch.object(ri, "_upload", return_value={"id": paper["id"], "references_found": []}) as up, \
         patch.object(ri, "_from_url") as from_url, \
         patch.object(ri, "_auto_tags") as auto:
        ri._run(job["id"], user_name=None, claims_model="litellm", skip_embedding=False,
                save_references=True)
    return ri.get_job(job["id"]), up, from_url, tag, auto


def test_self_pull_fills_the_paper_in_place_without_reference_tags():
    paper = {"id": "p1", "title": "T", "doi": "arXiv:2301.01234"}
    job, up, from_url, tag, auto = _run_self_pull(paper, (b"%PDF-1.7", "https://arxiv.org/pdf/2301.01234"))
    assert job["status"] == "done" and job["paper_id"] == "p1" and job["pdf"] is True
    assert up.call_args.args[-1] == "p1"          # uploaded as the stub, so the node is enriched
    from_url.assert_not_called()
    tag.assert_not_called()
    auto.assert_not_called()


def test_self_pull_without_open_pdf_is_an_error_not_a_metadata_import():
    paper = {"id": "p2", "title": "T", "doi": "10.1038/nature14539"}
    job, up, from_url, _, _ = _run_self_pull(paper, (None, "no open-access PDF found"))
    assert job["status"] == "error"
    assert "No open-access PDF" in job["error"]
    up.assert_not_called()
    from_url.assert_not_called()
    ri._jobs.clear()


def test_pull_pdf_route_refuses_papers_with_a_pdf_or_without_an_id():
    import pytest
    from fastapi import HTTPException
    from routers import papers as r

    def call(paper):
        with patch.object(r, "get_driver"), patch.object(r, "get_paper", return_value=paper), \
             patch("services.reference_import.start_job", return_value={"id": "j"}) as start:
            return r.pull_pdf("p"), start

    for paper, code in ((None, 404), ({"id": "p", "drive_file_id": "x", "doi": "10.1/x"}, 409),
                        ({"id": "p", "doi": None}, 422)):
        with pytest.raises(HTTPException) as e:
            call(paper)
        assert e.value.status_code == code
    out, start = call({"id": "p", "title": "T", "doi": "10.1038/nature14539"})
    assert out == {"id": "j"}
    assert start.call_args.kwargs["self_pull"] is True and start.call_args.kwargs["stub_id"] == "p"
