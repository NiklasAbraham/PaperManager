"""
Unit tests for pdf_parser and metadata_lookup services.
These tests are NOT marked integration — they run without network or Ollama.
"""
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

from services.pdf_parser import (
    extract_text,
    find_doi,
    extract_metadata_heuristic,
    extract_metadata,
)

FIXTURE = Path(__file__).parent / "fixtures" / "attention.pdf"


# ── extract_text ──────────────────────────────────────────────────────────────

def test_extract_text_returns_string():
    pdf_bytes = FIXTURE.read_bytes()
    text = extract_text(pdf_bytes)
    assert isinstance(text, str)
    assert len(text) > 0


def test_extract_text_contains_title():
    text = extract_text(FIXTURE.read_bytes())
    assert "Attention Is All You Need" in text


def test_extract_text_bad_bytes_returns_empty():
    assert extract_text(b"not a pdf") == ""


def _three_page_pdf() -> bytes:
    from io import BytesIO
    from pypdf import PdfReader, PdfWriter

    page = PdfReader(FIXTURE).pages[0]
    writer = PdfWriter()
    for _ in range(3):
        writer.add_page(page)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_extract_text_skips_a_page_pypdf_cannot_parse():
    """Nature's Extended Data figures overrun pypdf's token budget (LimitReachedError).
    That page is lost, the rest of the paper's text is kept (it used to be "" for all)."""
    from pypdf import PageObject
    from pypdf.errors import LimitReachedError

    real = PageObject.extract_text

    def flaky(self, *args, **kwargs):
        if self.page_number == 1:
            raise LimitReachedError("Reached maximum number of tokens per stream.")
        return real(self, *args, **kwargs)

    pdf_bytes = _three_page_pdf()
    assert extract_text(pdf_bytes).count("Attention Is All You Need") == 3
    with patch.object(PageObject, "extract_text", flaky):
        text = extract_text(pdf_bytes)
    assert text.count("Attention Is All You Need") == 2


def test_extract_metadata_keeps_text_when_a_page_fails():
    from pypdf import PageObject
    from pypdf.errors import LimitReachedError

    real = PageObject.extract_text

    def flaky(self, *args, **kwargs):
        if self.page_number == 2:
            raise LimitReachedError("Reached maximum number of tokens per stream.")
        return real(self, *args, **kwargs)

    with patch.object(PageObject, "extract_text", flaky), \
         patch("services.pdf_parser.extract_metadata_with_llm", return_value=None):
        result = extract_metadata(_three_page_pdf())
    assert "Attention Is All You Need" in result["raw_text"]
    assert result["title"] != "Unknown"


# ── find_doi ──────────────────────────────────────────────────────────────────

def test_find_doi_detects_arxiv_id():
    doi = find_doi("See arXiv:1706.03762 for details.")
    assert doi == "arXiv:1706.03762"


def test_find_doi_detects_real_doi():
    doi = find_doi("Published at DOI: 10.1145/3292500.3330701")
    assert doi == "10.1145/3292500.3330701"


def test_find_doi_strips_trailing_punctuation():
    doi = find_doi("Reference: 10.1007/s10994-021-05946-3.")
    assert doi == "10.1007/s10994-021-05946-3"


def test_find_doi_strips_supplemental_suffix():
    assert find_doi("doi: 10.1073/pnas.1611835114/-/DCSupplemental") == "10.1073/pnas.1611835114"


def test_find_doi_prefers_arxiv_over_doi():
    """arXiv ID checked before DOI pattern."""
    text = "arXiv:1706.03762 also has DOI 10.48550/arXiv.1706.03762"
    doi = find_doi(text)
    assert doi.startswith("arXiv:")


def test_find_doi_ignores_identifiers_in_references():
    """A cited arXiv id must not become the paper's own identifier."""
    text = ("Have cofolding methods moved beyond memorisation?\n"
            "https://doi.org/10.1101/2025.02.03.636309doi: bioRxiv preprint\n"
            "1 Introduction\nBody text.\nReferences\n"
            "[1] NeuralPLexer3. arXiv:2412.10743 (2024)\n")
    assert find_doi(text) == "10.1101/2025.02.03.636309"


def test_find_doi_ignores_identifiers_past_front_matter():
    text = "Title\n" + "body " * 3000 + "see arXiv:2412.10743"
    assert find_doi(text) is None


def test_find_doi_strips_glued_doi_token():
    assert find_doi("https://doi.org/10.1101/2025.02.03.636309doi: bioRxiv") == "10.1101/2025.02.03.636309"


def test_find_doi_returns_none_when_absent():
    assert find_doi("No identifier here.") is None


# ── extract_metadata_heuristic ────────────────────────────────────────────────

def test_heuristic_extracts_year():
    text = "Some Paper Title\nAuthor Name\nPublished 2021\nAbstract here."
    result = extract_metadata_heuristic(text)
    assert result["year"] == 2021


def test_heuristic_uses_first_line_as_title():
    text = "My Paper Title\nRest of text"
    result = extract_metadata_heuristic(text)
    assert result["title"] == "My Paper Title"


@pytest.mark.parametrize("head", [
    "Nature | www.nature.com | 1",
    "2 | Nature | www.nature.com",
    "Nature | Vol 654 | 18 June 2026 | 705",
    "Article",
    "Check for updates",
    "https://doi.org/10.1038/s41586-026-11370-1",
    "12",
])
def test_heuristic_skips_running_heads(head):
    text = f"{head}\nA general framework for modelling realistic\nprotein evolution in time\nAntoine Koehl"
    assert extract_metadata_heuristic(text)["title"] == "A general framework for modelling realistic"


def test_heuristic_keeps_a_title_in_another_script():
    assert extract_metadata_heuristic("Ηλεκτρονική δομή\n2021")["title"] == "Ηλεκτρονική δομή"


def test_heuristic_falls_back_to_first_line_when_all_are_heads():
    assert extract_metadata_heuristic("Article\n12\n")["title"] == "Article"


def test_heuristic_metadata_source():
    result = extract_metadata_heuristic("Title\n2020")
    assert result["metadata_source"] == "heuristic"


def test_heuristic_empty_text():
    result = extract_metadata_heuristic("")
    assert result["title"] == "Unknown"
    assert result["year"] is None


# ── extract_metadata (integration-free, mocked) ───────────────────────────────

def test_extract_metadata_uses_heuristic_when_no_doi():
    """No DOI → LLM disabled → heuristic used."""
    pdf_bytes = FIXTURE.read_bytes()
    # Patch Ollama to be unavailable so heuristic is used
    with patch("services.pdf_parser.extract_metadata_with_llm", return_value=None):
        result = extract_metadata(pdf_bytes)
    assert result["title"]  # some title extracted
    assert "raw_text" in result
    assert result["metadata_source"] in ("heuristic", "llm", "semantic_scholar", "crossref")


def test_extract_metadata_returns_raw_text():
    pdf_bytes = FIXTURE.read_bytes()
    with patch("services.pdf_parser.extract_metadata_with_llm", return_value=None):
        result = extract_metadata(pdf_bytes)
    assert "Attention" in result["raw_text"]


def test_extract_metadata_uses_llm_result_with_front_matter_doi():
    """Layer 1: the LLM's metadata wins; the DOI found in the PDF's front matter is kept."""
    pdf_bytes = FIXTURE.read_bytes()
    llm_result = {
        "title": "Attention Is All You Need",
        "authors": ["Ashish Vaswani", "Noam Shazeer"],
        "year": 2017,
        "abstract": "The dominant sequence transduction models are based on recurrent networks.",
        "doi": None,
    }
    with patch("services.pdf_parser.extract_metadata_with_llm", return_value=llm_result) as mock_llm, \
         patch("services.pdf_parser.find_doi", return_value="arXiv:1706.03762"):
        result = extract_metadata(pdf_bytes)
    mock_llm.assert_called_once()
    assert result["title"] == "Attention Is All You Need"
    assert result["authors"] == ["Ashish Vaswani", "Noam Shazeer"]
    assert result["doi"] == "arXiv:1706.03762"
    assert "Attention" in result["raw_text"]


def test_extract_metadata_falls_back_to_heuristics_without_llm_title():
    """Layer 2: when the LLM gives no title (or fails), heuristics fill in."""
    pdf_bytes = FIXTURE.read_bytes()
    for llm in ({"title": ""}, None, RuntimeError("LiteLLM down")):
        kwargs = {"side_effect": llm} if isinstance(llm, Exception) else {"return_value": llm}
        with patch("services.pdf_parser.extract_metadata_with_llm", **kwargs):
            result = extract_metadata(pdf_bytes)
        assert result["title"]
        assert "Attention" in result["raw_text"]


def test_extract_metadata_preview_skips_llm():
    with patch("services.pdf_parser.extract_metadata_with_llm") as mock_llm:
        result = extract_metadata(FIXTURE.read_bytes(), allow_llm=False, max_pages=1)
    mock_llm.assert_not_called()
    assert result["title"]


def test_extract_metadata_bad_pdf_still_returns_dict():
    with patch("services.pdf_parser.extract_metadata_with_llm", return_value=None):
        result = extract_metadata(b"garbage")
    assert isinstance(result, dict)
    assert "title" in result
