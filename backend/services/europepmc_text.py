"""Full text from Europe PMC for papers that have no PDF.

Europe PMC serves open-access articles and preprints as JATS XML. A paper without stored text is
looked up by DOI, the record's title is checked against the library's, and the XML is turned into
plain text and stored as `raw_text` with where it came from (`text_source`, `text_source_id`,
`text_license`, `text_fetched_at`). Text that is there is never replaced, and a paper with a PDF is
left to its PDF (services/stored_text.py). A PDF uploaded later replaces this text.

Backs the MCP tool `europepmc_full_text` (tools/europepmc_tools.py). No key; one request at a time.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone

import requests
from lxml import etree

from services.abstract_backfill import doi_for_lookup, titles_match
from services.stored_text import PROVENANCE  # noqa: F401 — the properties WRITE_QUERY sets

log = logging.getLogger(__name__)

API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
USER_AGENT = "PaperManager-europepmc/1.0"
TIMEOUT = 60
PAUSE = 0.3          # between two requests
MIN_CHARS = 2000     # shorter is front matter only, not a full text
MAX_PAPERS = 20

WRITE_QUERY = """
MATCH (p:Paper {id: $id})
WHERE (p.raw_text IS NULL OR trim(p.raw_text) = '') AND p.drive_file_id IS NULL
SET p.raw_text = $text, p.text_source = 'europepmc', p.text_source_id = $source_id,
    p.text_license = $license, p.text_fetched_at = $now
RETURN p.id AS id
"""

# Elements that are never prose: identifiers, graphics, cross-reference targets.
_SKIP = {"object-id", "graphic", "inline-graphic", "media", "supplementary-material", "permissions",
         "funding-source", "contrib-group", "journal-meta"}
_BLOCKS = {"sec", "p", "fig", "table-wrap", "list", "ref-list", "boxed-text",
           "fn-group", "ack", "app", "app-group", "fig-group", "table-wrap-group", "disp-quote",
           "def-list", "glossary", "notes", "supplementary-material", "floats-group"}


class EuropePMCError(RuntimeError):
    """The service did not answer; try again later."""


def _get(url: str, params: dict | None = None) -> requests.Response | None:
    """GET with one retry; None for 404, EuropePMCError when the service does not answer."""
    problem = ""
    for attempt in range(2):
        time.sleep(PAUSE if attempt == 0 else 3)
        try:
            response = requests.get(url, params=params, timeout=TIMEOUT,
                                    headers={"User-Agent": USER_AGENT})
        except requests.RequestException as exc:
            problem = type(exc).__name__
            continue
        if response.status_code == 404:
            return None
        if response.status_code < 400:
            return response
        problem = f"HTTP {response.status_code}"
        if response.status_code not in (429, 500, 502, 503, 504):
            break
    raise EuropePMCError(f"Europe PMC did not answer ({problem})")


def find_record(doi: str) -> dict | None:
    """The Europe PMC record with this DOI, preferring one whose full text is open."""
    response = _get(API + "/search", {"query": f'DOI:"{doi}"', "format": "json",
                                      "resultType": "core", "pageSize": 5})
    if response is None:
        return None
    rows = [r for r in response.json().get("resultList", {}).get("result", [])
            if (r.get("doi") or "").lower() == doi]
    return max(rows, key=lambda r: full_text_id(r) is not None, default=None)


def full_text_id(record: dict) -> str | None:
    """The id `fullTextXML` answers to (a PMC id, or PPR… for a preprint); None if not open."""
    if record.get("isOpenAccess") != "Y" or record.get("inEPMC") != "Y":
        return None
    if record.get("pmcid"):
        return record["pmcid"]
    ids = (record.get("fullTextIdList") or {}).get("fullTextId") or []
    return ids[0] if ids else None


# ── JATS → plain text ────────────────────────────────────────────────────────

def _name(element) -> str:
    return etree.QName(element).localname if isinstance(element.tag, str) else ""


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _unpad(tex: str) -> str:
    """Springer wraps every symbol in many redundant brace pairs; keep one of each stack."""
    pairs, stack = {}, []
    for i, char in enumerate(tex):
        if char in "{}" and tex[i - 1:i] != "\\":
            if char == "{":
                stack.append(i)
            elif stack:
                pairs[stack.pop()] = i
    drop = {k for i, j in pairs.items() if pairs.get(i + 1) == j - 1 for k in (i, j)}
    return "".join(c for i, c in enumerate(tex) if i not in drop)


def _tex(element) -> str:
    """The formula of a tex-math element, without the LaTeX document some publishers wrap it in."""
    tex = "".join(element.itertext())
    body = re.search(r"\\begin\{document\}(.*)\\end\{document\}", tex, re.S)
    return _unpad((body.group(1) if body else tex).strip())


def _inline(element, skip: str = "") -> str:
    """The running text of an element; block children are left to `_blocks`."""
    parts = [element.text or ""]
    for child in element:
        name = _name(child)
        if name == "alternatives":          # the same formula as TeX and as MathML: take one
            tex = next((c for c in child if _name(c) == "tex-math"), None)
            chosen = tex if tex is not None else next((c for c in child if _name(c) != "graphic"), None)
            if tex is not None:
                parts.append(_tex(tex))
            elif chosen is not None:
                parts.append(_inline(chosen))
        elif name == "tex-math":
            parts.append(_tex(child))
        elif name == "disp-formula":        # stays where the sentence has it
            parts.append(f" {_formula(child)} ")
        elif name and name != skip and name not in _SKIP and name not in _BLOCKS:
            parts.append(_inline(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _formula(element) -> str:
    """A display formula followed by its number."""
    number = _squash(" ".join(_inline(c) for c in element if _name(c) == "label"))
    text = _squash(_inline(element, skip="label"))
    return f"{text} ({number.strip('()')})" if number else text


def _joined(element, skip: str = "label") -> str:
    """The children of a caption or list item, one after the other."""
    return _squash(" ".join(_inline(c) for c in element if _name(c) != skip))


def _blocks(element, out: list[str]) -> None:
    """Append the element's text to `out`, one heading, paragraph, caption or reference each."""
    name = _name(element)
    if not name or (name in _SKIP and name != "supplementary-material"):
        return
    if name == "ref-list":
        refs = [_reference(r) for r in element if _name(r) == "ref"]
        if refs:
            out.append("References")
            out.append("\n".join(refs))
        for child in element:
            if _name(child) == "ref-list":
                _blocks(child, out)
        return
    if name in ("fig", "table-wrap"):
        label = _squash(" ".join(_inline(c) for c in element if _name(c) == "label"))
        caption = _squash(" ".join(_joined(c) for c in element if _name(c) == "caption"))
        head = _squash(f"{label}. {caption}" if label and caption else label or caption)
        rows = []
        for row in element.iter("{*}tr"):
            rows.append("\t".join(_squash(_inline(cell)) for cell in row))
        text = "\n".join(filter(None, [head, *rows]))
        if text:
            out.append(text)
        return
    if name == "list":
        items = [_joined(item) for item in element if _name(item) == "list-item"]
        out.extend(f"- {item}" for item in items if item)
        return
    if name in ("p", "disp-formula", "title"):
        text = _formula(element) if name == "disp-formula" else _squash(_inline(element))
        if text:
            out.append(text)
        if name != "title":
            for child in element:           # figures and lists nested inside a paragraph
                if _name(child) in _BLOCKS:
                    _blocks(child, out)
        return
    for child in element:
        if _name(child) != "label":
            _blocks(child, out)


def _reference(ref) -> str:
    label = _squash(" ".join(_inline(c) for c in ref if _name(c) == "label"))
    cites = [c for c in ref.iter() if _name(c) in ("mixed-citation", "element-citation")]
    if not cites:
        return label
    # mixed-citation carries its own punctuation; element-citation is bare fields
    if _name(cites[0]) == "mixed-citation":
        body = _inline(cites[0])
    else:
        body = " ".join(t.strip() for t in cites[0].itertext() if t.strip())
    return _squash(f"{label} {body}")


def jats_to_text(xml: bytes) -> tuple[str, bool]:
    """(plain text, whether the article had a body). Raises ValueError on unreadable XML."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(xml, parser)
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"unreadable XML: {exc}") from None
    out: list[str] = []
    title = root.find(".//{*}article-meta/{*}title-group/{*}article-title")
    if title is not None:
        out.append(_squash(_inline(title)))
    for abstract in root.findall(".//{*}article-meta/{*}abstract"):
        if abstract.get("abstract-type") not in (None, "summary"):
            continue
        out.append("Abstract")
        _blocks(abstract, out)
    body = root.find("{*}body")
    for part in (body, root.find("{*}floats-group"), root.find("{*}back")):
        if part is not None:
            _blocks(part, out)
    return "\n\n".join(filter(None, out)), body is not None


# ── library ──────────────────────────────────────────────────────────────────

def fetch(driver, paper_id: str, dry_run: bool = False) -> dict:
    """Give one paper its text. `status`: added | would_add | has_text | has_pdf | no_doi |
    not_found | not_open | title_mismatch | no_body | changed | missing | error."""
    from db.queries.papers import get_paper

    paper = get_paper(driver, paper_id)
    if not paper:
        return {"paper_id": paper_id, "status": "missing"}
    out = {"paper_id": paper_id, "title": paper.get("title", "")}
    if (paper.get("raw_text") or "").strip():
        return {**out, "status": "has_text"}
    if paper.get("drive_file_id"):
        return {**out, "status": "has_pdf"}
    doi = doi_for_lookup(paper.get("doi"))
    if not doi:
        return {**out, "status": "no_doi"}
    try:
        record = find_record(doi)
        if record is None:
            return {**out, "status": "not_found"}
        source_id = full_text_id(record)
        if not source_id:
            return {**out, "status": "not_open"}
        if not titles_match(paper.get("title"), record.get("title")):
            return {**out, "status": "title_mismatch", "europepmc_title": record.get("title")}
        response = _get(f"{API}/{source_id}/fullTextXML")
        if response is None:
            return {**out, "status": "not_open"}
        text, has_body = jats_to_text(response.content)
    except (EuropePMCError, ValueError) as exc:
        return {**out, "status": "error", "error": str(exc)}
    if not has_body or len(text) < MIN_CHARS:
        return {**out, "status": "no_body"}
    out.update(source_id=source_id, license=record.get("license"), chars=len(text))
    if dry_run:
        return {**out, "status": "would_add"}
    with driver.session() as session:
        written = session.run(WRITE_QUERY, id=paper_id, text=text, source_id=source_id,
                              license=record.get("license"),
                              now=datetime.now(timezone.utc).isoformat()).single()
    if not written:
        return {**out, "status": "changed"}
    log.info("Full text from Europe PMC | paper=%s | %s | chars=%d", paper_id, source_id, len(text))
    return {**out, "status": "added"}
