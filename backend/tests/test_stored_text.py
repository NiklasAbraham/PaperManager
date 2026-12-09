"""services/stored_text.py: a paper whose upload stored the PDF but no text gets the text
back from the PDF instead of a 422. Pure: Drive and Neo4j are patched."""
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from services.stored_text import NO_TEXT_DETAIL, NO_TEXT_IN_PDF_DETAIL, paper_text, require_paper_text

FIXTURE = Path(__file__).parent / "fixtures" / "attention.pdf"


def test_stored_text_is_returned_without_touching_the_pdf():
    paper = {"id": "p1", "raw_text": "Stored text.", "drive_file_id": "f1"}
    with patch("services.drive.download_pdf") as download:
        assert require_paper_text(object(), paper) == "Stored text."
    download.assert_not_called()


def test_missing_text_is_recovered_from_the_stored_pdf_and_saved():
    paper = {"id": "p1", "raw_text": "", "drive_file_id": "f1"}
    driver = object()
    with patch("services.drive.download_pdf", return_value=FIXTURE.read_bytes()) as download, \
         patch("db.queries.papers.update_paper") as update:
        text = require_paper_text(driver, paper)
    download.assert_called_once_with("f1")
    assert "Attention Is All You Need" in text
    update.assert_called_once_with(driver, "p1", {"raw_text": text})
    assert paper["raw_text"] == text


def test_no_pdf_keeps_the_upload_first_422():
    with pytest.raises(HTTPException) as exc:
        require_paper_text(object(), {"id": "p1", "raw_text": None})
    assert exc.value.status_code == 422
    assert exc.value.detail == NO_TEXT_DETAIL


def test_pdf_without_text_says_so():
    paper = {"id": "p1", "raw_text": "", "drive_file_id": "f1"}
    with patch("services.drive.download_pdf", return_value=b"not a pdf"), \
         patch("db.queries.papers.update_paper") as update:
        with pytest.raises(HTTPException) as exc:
            require_paper_text(object(), paper)
    assert exc.value.detail == NO_TEXT_IN_PDF_DETAIL
    update.assert_not_called()


def test_unreadable_pdf_returns_empty_text():
    paper = {"id": "p1", "raw_text": "", "drive_file_id": "f1"}
    with patch("services.drive.download_pdf", side_effect=RuntimeError("Drive down")):
        assert paper_text(object(), paper) == ""
