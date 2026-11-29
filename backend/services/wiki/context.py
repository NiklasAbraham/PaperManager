"""Wiki pages as compiled context for the knowledge chat (an ``@project:`` mention)."""
from __future__ import annotations

import logging

from db.queries import wiki as q
from services.reports.retrieval import query_terms

log = logging.getLogger(__name__)

BUDGET_CHARS = 24_000


def _matching_projects(driver, value: str) -> list[dict]:
    """Visible projects whose name contains ``value`` (as the chat's project mention matches)."""
    from db.queries.visibility import project_visibility_clause

    clause, params = project_visibility_clause("proj")
    with driver.session() as session:
        result = session.run(
            f"""
            MATCH (proj:Project)-[:HAS_WIKI]->(:Wiki)
            WHERE toLower(proj.name) CONTAINS $val AND {clause}
            RETURN proj.id AS id, proj.name AS name LIMIT 3
            """,
            val=value.replace("-", " ").lower(),
            **params,
        )
        return [dict(r) for r in result]


def _score(page: dict, terms: list[str]) -> int:
    title = (page.get("title") or "").lower()
    text = ((page.get("summary") or "") + " " + (page.get("markdown") or "")).lower()
    return sum(5 * (t in title) + min(text.count(t), 5) for t in terms)


def wiki_context(driver, value: str, question: str, budget: int = BUDGET_CHARS) -> list[dict]:
    """For each project matching the mention: ``{"project_id", "project_name", "block", "pages"}``.

    The block lists every page (title and summary), then the overview and the concept pages that
    best match the question, in full, until ``budget`` characters are used.
    """
    out = []
    try:
        projects = _matching_projects(driver, value)
    except Exception as exc:  # noqa: BLE001 — the chat works without the wiki
        log.warning("wiki context: project lookup failed: %s", exc)
        return []
    for proj in projects:
        pages = [p for p in q.pages_with_markdown(driver, proj["id"]) if p.get("kind") in ("overview", "concept")]
        if not pages:
            continue
        terms = query_terms(question)
        listing = "\n".join(f"- {p.get('title')}: {p.get('summary') or ''}" for p in pages)
        ranked = sorted(pages, key=lambda p: (p.get("kind") != "overview", -_score(p, terms), p.get("title") or ""))
        parts = [f"### Wiki of the project “{proj['name']}”\nPages:\n{listing}"]
        used = len(parts[0])
        included = []
        for p in ranked:
            section = f"#### {p.get('title')}\n{p.get('markdown') or ''}"
            if used + len(section) > budget and included:
                break
            parts.append(section[: max(0, budget - used)])
            used += len(section)
            included.append(p.get("title") or p["slug"])
        out.append({"project_id": proj["id"], "project_name": proj["name"], "block": "\n\n".join(parts),
                    "pages": included})
    return out
