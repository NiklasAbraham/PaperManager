import re
import json
import logging
from pypdf import PdfReader
from io import BytesIO

log = logging.getLogger(__name__)

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)")
DOI_URL_RE = re.compile(r"doi\.org/(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
ARXIV_RE = re.compile(r"arXiv[:\s](\d{4}\.\d{4,5})", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
# Year that appears near "published" / "online" — more reliable than first year in text
_PUBLISHED_YEAR_RE = re.compile(r"(?:published[^\n]{0,40}?|online[^\n]{0,20}?)\b((19|20)\d{2})\b", re.IGNORECASE)
# Matches "Abstract" / "ABSTRACT" heading followed by the abstract text
ABSTRACT_RE = re.compile(
    r"(?:^|\n)(?:abstract|summary)\s*[:\n\r]+\s*(.*?)(?=\n\s*(?:\d[\.\s]|introduction|keywords|key\s+words|1\s+intro|\Z))",
    re.IGNORECASE | re.DOTALL,
)


# ── Text extraction ───────────────────────────────────────────────────────────

def extract_text(pdf_bytes: bytes, max_pages: int | None = None) -> str:
    """Extract text from a PDF.

    max_pages limits how many leading pages are read — used by the upload-queue
    preview, where only the first page or two is needed for metadata and reading
    a full 100+ page document would be needlessly slow (pypdf is CPU-bound).

    Pages are read one at a time and a page pypdf cannot parse is skipped. Nature's
    Extended Data figures overrun pypdf's per-stream token budget (LimitReachedError);
    when all pages shared one try, that single page threw away the text of the whole
    paper, which was then saved with no raw_text and a running head as its title.
    """
    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        n_pages = len(reader.pages)
    except Exception as exc:
        log.warning("PDF text extraction: could not open the PDF (%s)", exc)
        return ""
    if max_pages is not None:
        n_pages = min(n_pages, max_pages)
    pages: list[str] = []
    skipped: list[str] = []
    for i in range(n_pages):
        try:
            pages.append(reader.pages[i].extract_text() or "")
        except Exception as exc:
            skipped.append(f"{i + 1} ({type(exc).__name__})")
    if skipped:
        log.warning("PDF text extraction: skipped %d of %d pages: %s",
                    len(skipped), n_pages, ", ".join(skipped))
    return "\n".join(pages).strip()


# ── DOI / arXiv ID detection ─────────────────────────────────────────────────

_SUPPLEMENTAL_RE = re.compile(r"[/-]+(DCSupplemental|supplementary|supp|SI|S\d+).*$", re.IGNORECASE)
# pypdf glues the next token onto a DOI when a running header is laid out out of
# order, e.g. bioRxiv's "https://doi.org/10.1101/2025.02.03.636309doi: bioRxiv".
_GLUED_TAIL_RE = re.compile(r"(doi:?|https?:.*)$", re.IGNORECASE)
_REFERENCES_RE = re.compile(r"\n\s*(?:\d+\.?\s*)?(?:references|bibliography|literature cited)\s*\n", re.IGNORECASE)
# Only the front matter identifies the paper itself; further in, every arXiv id
# or DOI belongs to a cited work (a reference's arXiv id once made an upload
# match a different paper in the library as a "duplicate").
_FRONT_MATTER_CHARS = 8000


def _clean_doi(raw: str) -> str | None:
    """Strip trailing punctuation, glued tokens, supplemental suffixes; reject truncated DOIs."""
    raw = _GLUED_TAIL_RE.sub("", raw.rstrip(".,;)")).rstrip(".,;)")
    prefix, _, suffix = raw.partition("/")
    # Supplemental markers follow the suffix; matching them against the whole DOI
    # read the "/s10994" of a Springer DOI (10.1007/s10994-...) as one and cut it off.
    suffix = _SUPPLEMENTAL_RE.sub("", suffix)
    return f"{prefix}/{suffix}" if len(suffix) >= 4 else None


def _front_matter(text: str) -> str:
    refs = _REFERENCES_RE.search(text)
    return (text[:refs.start()] if refs else text)[:_FRONT_MATTER_CHARS]


def find_doi(text: str) -> str | None:
    """The paper's own arXiv id or DOI, searched in its front matter only."""
    text = _front_matter(text)
    arxiv = ARXIV_RE.search(text)
    if arxiv:
        return f"arXiv:{arxiv.group(1)}"
    # Try URL form first (doi.org/10.xxx) — common in PDF headers
    url_match = DOI_URL_RE.search(text)
    if url_match:
        cleaned = _clean_doi(url_match.group(1))
        if cleaned:
            return cleaned
    # Bare DOI form
    doi = DOI_RE.search(text)
    if doi:
        cleaned = _clean_doi(doi.group(1))
        if cleaned:
            return cleaned
    return None


# ── Author cleaning ──────────────────────────────────────────────────────────

# Double-blind submissions (ICML/NeurIPS/ICLR templates) print a placeholder where the byline
# goes, e.g. "Anonymous Authors1" with the affiliation footnote glued on; the LLM reads it as
# a name and the upload created a Person called "Anonymous Authors".
_PLACEHOLDER_AUTHOR_RE = re.compile(
    r"^(?:anonymous|anonymi[sz]ed)(?:\s+(?:authors?|submission))?"
    r"|^(?:authors?|author names?)(?:\s+(?:withheld|hidden|omitted))?$"
    r"|^(?:unknown|n/?a|none|et al\.?)$",
    re.IGNORECASE,
)
# Review templates number every line in the margin; pypdf emits them as "000", "001", …
# lines that eat the LLM's first-page window before the title.
_LINE_NUMBER_RE = re.compile(r"^\s*\d{3}\s*$\n?", re.MULTILINE)


def clean_authors(names) -> list[str]:
    """Strip footnote markers and drop placeholders ("Anonymous Authors", "Unknown");
    keeps order, removes repeats."""
    out: list[str] = []
    for raw in names or []:
        name = re.sub(r"[\d*†‡§¶∗,;]+$", "", str(raw).strip()).strip()
        if not name or _PLACEHOLDER_AUTHOR_RE.match(name) or name in out:
            continue
        out.append(name)
    return out


def strip_line_numbers(text: str) -> str:
    return _LINE_NUMBER_RE.sub("", text)


# ── Layer 2: LLM via LiteLLM ──────────────────────────────────────────────────

def extract_metadata_with_llm(first_page_text: str) -> dict | None:
    try:
        from services.litellm_client import chat_completion

        prompt = f"""Extract metadata from this academic paper's first page.
Return ONLY valid JSON with exactly these keys:
title (string), authors (list of strings), year (integer or null),
venue (string or null), abstract (string or null)

Paper text:
{first_page_text[:3000]}
"""
        raw = chat_completion(
            messages=[{"role": "user", "content": prompt}],
            json_mode=True,
        )
        data = json.loads(raw)
        return {
            "title": str(data.get("title") or "").strip(),
            "authors": clean_authors(data.get("authors")),
            "year": data.get("year"),
            "venue": data.get("venue"),
            "abstract": data.get("abstract"),
            "doi": None,
            "citation_count": None,
            "topics": [],
            "metadata_source": "llm",
        }
    except Exception as e:
        log.warning("LLM metadata extraction failed: %s", e)
        return None


# ── Abstract extraction from raw text ─────────────────────────────────────────

_ABSTRACT_HEADER_RE = re.compile(
    r"^(?:abstract|summary|description|overview)\s*[:\-–]?\s*",
    re.IGNORECASE,
)


def _clean_abstract(text: str) -> str:
    """Strip any leading 'Abstract' / 'Abstract:' heading from an abstract string."""
    return _ABSTRACT_HEADER_RE.sub("", text.strip()).strip()


def extract_abstract_from_text(text: str) -> str | None:
    m = ABSTRACT_RE.search(text)
    if not m:
        return None
    abstract = _clean_abstract(m.group(1))
    # Collapse excessive whitespace / newlines
    abstract = re.sub(r"\s*\n\s*", " ", abstract).strip()
    return abstract if len(abstract) > 50 else None


def extract_abstract_with_ai(text: str, document_type: str | None = None) -> str | None:
    """Use Claude to flexibly extract the abstract/description from document text.

    The prompt is adapted based on document_type:
    - 'paper' (default): look for the abstract section
    - 'book': look for the back-cover description, preface, or introduction overview
    - 'lecture_deck': look for the overview, objectives, or opening slide summary
    - 'news_article': use the standfirst/lede (opening paragraph) as the description
    """
    _PROMPTS = {
        "news_article": (
            "This is text from a news article (it may come from a scanned or OCR'd newspaper).\n"
            "Extract a concise description of what the article is about — prefer the standfirst / "
            "lede (the opening paragraph), or write a one-sentence summary of the story if none exists.\n"
            "Ignore surrounding noise from other articles on the same page.\n"
            "Return ONLY the description text itself — no label or prefix.\n"
            "If nothing suitable exists, return an empty string.\n\n"
            f"Article text:\n{text[:5000]}"
        ),
        "book": (
            "This is text from a book. Extract a concise description of the book — "
            "this may come from a preface, introduction, back-cover blurb, or an 'About this book' section.\n"
            "Return ONLY the description text itself — no label or prefix.\n"
            "If nothing suitable exists, return an empty string.\n\n"
            f"Book text:\n{text[:5000]}"
        ),
        "lecture_deck": (
            "This is text from a lecture slide deck. Extract a short overview or description of what the "
            "slides cover — this may come from an overview slide, learning objectives, or opening summary.\n"
            "Return ONLY the description text itself — no label or prefix.\n"
            "If nothing suitable exists, return an empty string.\n\n"
            f"Slide text:\n{text[:5000]}"
        ),
    }
    prompt = _PROMPTS.get(document_type or "paper") or (
        "Extract the abstract from this academic paper text.\n"
        "Return ONLY the abstract text itself — no label, no prefix like 'Abstract:' or 'Summary:'.\n"
        "If there is no abstract, return an empty string.\n\n"
        f"Paper text:\n{text[:5000]}"
    )
    try:
        from services.litellm_client import chat_completion

        raw = chat_completion(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1024,
        )
        result = _clean_abstract(raw)
        return result if len(result) > 50 else None
    except Exception:
        log.debug("AI abstract extraction failed", exc_info=True)
        return None


# ── Layer 3: regex heuristics ─────────────────────────────────────────────────

# Running heads and folios printed above the title on page 1, e.g. Nature's
# "Nature | www.nature.com | 1" and "2 | Nature | www.nature.com", or a lone "Article".
_RUNNING_HEAD_RE = re.compile(
    r"www\.|https?://|^\d+\s*\||\|\s*\d+$"
    r"|^(?:article|letter|review|research article|open access|check for updates)$",
    re.IGNORECASE,
)


def _is_running_head(line: str) -> bool:
    return (line.count("|") >= 2 or bool(_RUNNING_HEAD_RE.search(line))
            or not re.search(r"[^\W\d_]{3}", line))


def extract_metadata_heuristic(text: str) -> dict:
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    title = next((l for l in lines if not _is_running_head(l)), lines[0] if lines else "Unknown")
    pub = _PUBLISHED_YEAR_RE.search(text[:3000])
    year_match = pub or YEAR_RE.search(text[:3000])
    year = int((pub.group(1) if pub else year_match.group())) if year_match else None
    abstract = extract_abstract_from_text(text)
    return {
        "title": title,
        "authors": [],
        "year": year,
        "venue": None,
        "abstract": abstract,
        "doi": None,
        "citation_count": None,
        "topics": [],
        "metadata_source": "heuristic",
    }


# ── Main entry point ──────────────────────────────────────────────────────────

def _fill_missing_abstract(result: dict, text: str) -> dict:
    """If the result has no abstract, try regex then Claude AI extraction."""
    if not result.get("abstract"):
        result["abstract"] = extract_abstract_from_text(text)
    if not result.get("abstract"):
        log.debug("Regex abstract extraction failed — trying Claude AI")
        result["abstract"] = extract_abstract_with_ai(text)
    return result


def extract_metadata(pdf_bytes: bytes, *, allow_llm: bool = True, max_pages: int | None = None) -> dict:
    """Extract metadata from PDF.

    Strategy:
    1. LLM (Gemma via LiteLLM) — primary extractor when allow_llm=True.
    2. Heuristics — fast fallback (always succeeds).

    max_pages limits PDF text extraction to the first N pages. The upload-queue
    preview passes max_pages so it only reads the title page(s) instead of the
    whole document — this keeps the queue fast and avoids serializing large
    CPU-bound pypdf reads when many papers are dropped at once.
    """
    text = extract_text(pdf_bytes, max_pages=max_pages)
    doi = find_doi(text)
    log.info("Extracting metadata | doi=%s | text_len=%d | max_pages=%s", doi, len(text), max_pages)

    # Layer 1: LLM (Gemma via LiteLLM) — primary metadata extractor.
    if allow_llm:
        first_page = strip_line_numbers(text)[:3000]
        try:
            result = extract_metadata_with_llm(first_page)
            if result and result.get("title"):
                log.info("Metadata via LLM (layer 1) | title=%.60s", result.get("title"))
                if doi:
                    result["doi"] = doi
                result["raw_text"] = text
                return _fill_missing_abstract(result, text)
            log.warning("LLM returned no usable title — falling back to heuristics")
        except Exception as e:
            log.warning("LLM metadata extraction failed: %s", e)

    # Layer 2: heuristics (fast; also the path used for allow_llm=False preview).
    log.info("Metadata via heuristics (layer 2)")
    result = extract_metadata_heuristic(text)
    if doi:
        result["doi"] = doi
    result["raw_text"] = text
    return result
