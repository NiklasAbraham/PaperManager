"""Read-only keyword search over OpenAlex, marked with what the library already holds.

Backs the MCP tool `openalex_search` (tools/openalex_tools.py). Nothing is added to the
library; the membership check is services/library_lookup.py, one batch per search.
"""
from __future__ import annotations

import html
import os
import re

import requests

from config import settings
from db.connection import get_driver
from services.library_lookup import lookup

MAX_LIMIT = 50
_AUTHORS_MAX = 8  # large collaborations list thousands; `author_count` gives the full number
_FIELDS = "id,doi,display_name,publication_year,authorships,cited_by_count,open_access"


def _get(params: dict) -> dict:
    key = os.getenv("OPENALEX_API_KEY")
    if key:
        params["api_key"] = key
    try:
        response = requests.get("https://api.openalex.org/works", params=params, timeout=20)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        status = exc.response.status_code if exc.response is not None else "unavailable"
        raise RuntimeError(f"OpenAlex request failed ({status})") from None


def search(query: str, year: str = "", limit: int = 10) -> dict:
    """Keyword search, best match first. ``year`` is "2024" or a range "2020-2024"."""
    query, year = (query or "").strip(), str(year or "").strip()
    if not query or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"Give a query and a limit of 1–{MAX_LIMIT}")
    if year and not re.fullmatch(r"\d{4}(-\d{4})?", year):
        raise ValueError("Give year as 2024 or as a range 2020-2024")

    params = {"search": query, "per_page": limit, "select": _FIELDS}
    if year:
        params["filter"] = "publication_year:" + year
    data = _get(params)

    works = []
    for w in data["results"]:
        authors = [a["author"]["display_name"] for a in w.get("authorships") or []]
        work = {
            "title": html.unescape(w.get("display_name") or ""),
            "authors": authors[:_AUTHORS_MAX],
            "author_count": len(authors),
            "year": w.get("publication_year"),
            "doi": (w.get("doi") or "").removeprefix("https://doi.org/") or None,
            "openalex_id": w["id"].rsplit("/", 1)[1],
            "citations": w.get("cited_by_count", 0),
            "open_access_url": (w.get("open_access") or {}).get("oa_url"),
            "in_library": False,
        }
        works.append(work)

    if works:
        found = lookup(get_driver(), [w["doi"] or "" for w in works], [w["title"] for w in works],
                       url_base=settings.frontend_url)
        for work, row in zip(works, found["items"]):
            match = row["match"]
            if match:
                best = match[0] if isinstance(match, list) else match
                work["in_library"] = True
                work["library"] = {k: best[k] for k in ("id", "url", "reference_stub")}

    return {"query": query, "total": data["meta"]["count"], "works": works}
