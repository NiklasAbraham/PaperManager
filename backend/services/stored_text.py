"""A paper's extracted text, recovered from its stored PDF when the text is missing.

Before pdf_parser.extract_text read pages one at a time, a single page pypdf could not
parse (Nature's Extended Data figures) lost the text of the whole paper: the upload saved
the PDF but no raw_text, and every endpoint that works on the text answered 422 "upload
the PDF first" although the PDF was there. Those endpoints call require_paper_text(): it
returns the stored text, or extracts it once from the stored PDF and saves it on the paper.
"""
from __future__ import annotations

import logging

from fastapi import HTTPException

log = logging.getLogger(__name__)

# Set beside raw_text when the text did not come from the PDF (services/europepmc_text.py).
PROVENANCE = ("text_source", "text_source_id", "text_license", "text_fetched_at")

NO_TEXT_DETAIL = "No extracted text stored for this paper — upload the PDF first"
NO_TEXT_IN_PDF_DETAIL = (
    "The stored PDF has no extractable text (a scan without a text layer?) — "
    "upload a PDF with selectable text"
)


def paper_text(driver, paper: dict) -> str:
    """The paper's raw_text; when it is empty and a PDF is stored, extract and save it."""
    text = paper.get("raw_text") or ""
    if text.strip() or not paper.get("drive_file_id"):
        return text

    from db.queries.papers import update_paper
    from services.drive import download_pdf
    from services.pdf_parser import extract_text

    try:
        pdf_bytes = download_pdf(paper["drive_file_id"])
    except Exception as exc:
        log.warning("Stored PDF could not be read | paper=%s | %s", paper.get("id"), exc)
        return ""
    text = extract_text(pdf_bytes)
    if text.strip():
        update_paper(driver, paper["id"], {"raw_text": text})
        paper["raw_text"] = text
        log.info("Text recovered from the stored PDF | paper=%s | chars=%d", paper["id"], len(text))
    return text


def require_paper_text(driver, paper: dict) -> str:
    """paper_text(), or HTTP 422 saying why there is none."""
    text = paper_text(driver, paper)
    if not text.strip():
        detail = NO_TEXT_IN_PDF_DETAIL if paper.get("drive_file_id") else NO_TEXT_DETAIL
        raise HTTPException(status_code=422, detail=detail)
    return text
