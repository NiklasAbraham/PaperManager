"""MCP tool for full text without a PDF (services/europepmc_text.py)."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from config import settings
from db.connection import get_driver
from tools._compact import json_tool


def register(mcp: FastMCP):
    @json_tool(mcp)
    def europepmc_full_text(paper_ids: list[str], dry_run: bool = False) -> dict:
        """Full text from Europe PMC (open-access life sciences, by DOI) for papers WITHOUT a
        PDF; never replaces text. Up to 20 ids; dry_run only reports."""
        from services.europepmc_text import MAX_PAPERS, fetch

        if not paper_ids or len(paper_ids) > MAX_PAPERS:
            return {"error": f"Give 1–{MAX_PAPERS} paper ids"}
        driver = get_driver()
        base = settings.frontend_url.rstrip("/")
        results = [{**fetch(driver, pid, dry_run), "url": f"{base}/paper/{pid}"}
                   for pid in dict.fromkeys(paper_ids)]
        return {"dry_run": dry_run, "results": results}
