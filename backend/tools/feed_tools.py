"""Feed by project: which new preprints are closest to a project. Read-only, no language model: the
vectors are read from the library and feed stores in follow mode (services/feed/project_feed.py,
.specs/023_feed_by_project.md)."""
from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from config import settings
from services import similar_search as ss
from services.auth import get_request_user
from services.feed import project_feed
from tools._compact import json_tool

log = logging.getLogger(__name__)


def _user() -> str:
    return get_request_user() or settings.default_user_name


def _run(fn, *args, **kw) -> dict:
    try:
        return fn(_user(), *args, follow=True, **kw)
    except ss.SimilarError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a clear message for the model, never a stack trace
        log.warning("Feed by project failed: %s", exc)
        return {"error": f"feed by project failed ({type(exc).__name__}); is the backend running?"}


def register(mcp: FastMCP) -> None:
    @json_tool(mcp)
    def feed_for_project(project: str, days: int = 7, k: int = 10, include_rated: bool = False,
                         include_owned: bool = False) -> dict:
        """Closest new feed preprints to a project (id or name), best first. percentile = rank among the
        window's feed papers (read this); closeness = cosine to the project's 3 nearest papers; also
        library_closeness and the nearest project paper. Owned papers are left out; include_rated shows rated ones."""
        return _run(project_feed.project_feed, project.strip(), days=days, k=k, include_rated=include_rated,
                    include_owned=include_owned)

    @json_tool(mcp)
    def feed_projects(days: int = 7, per_project: int = 3) -> dict:
        """Each project with its closest new feed papers of the last `days` (fields as feed_for_project), plus
        the closest to the whole library: which project does a new paper belong to."""
        return _run(project_feed.projects_overview, days=days, per_project=per_project)
