"""MCP tool for finding papers outside the library (services/openalex_search.py)."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from tools._compact import json_tool


def register(mcp: FastMCP):
    @json_tool(mcp)
    def openalex_search(query: str, year: str = "", limit: int = 10) -> dict:
        """Keyword search over OpenAlex for papers, also ones not in the library; adds nothing.
        year: "2024" or "2020-2024"; limit 1–50. `in_library` marks those already held."""
        from services.openalex_search import search
        return search(query, year, limit)
