import os
import re

import httpx
from mcp.server.fastmcp import FastMCP

from db.connection import get_driver
from config import settings
from services.pdf_import import api_headers, find_any, find_complete, import_entry, label, project_id_for
from services.upload_jobs import file_sha256, get_store, start_upload, view

# Host directory bind-mounted read-only at the same path in the backend container
# (docker-compose.yml), so a host path given to upload_pdf resolves unchanged.
HOST_IMPORT_ROOT = os.environ.get("HOST_IMPORT_ROOT", "")

ARXIV_RE = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?)$", re.IGNORECASE)
DOI_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)?(10\.\d{4,9}/\S+)$", re.IGNORECASE)


def entry_for(source: str) -> dict:
    """Manifest entry (see services.pdf_import) for a path, URL, arXiv id or DOI."""
    s = source.strip()
    if m := ARXIV_RE.match(s):
        return {"arxiv": m.group(1)}
    if m := DOI_RE.match(s):
        doi = m.group(1)
        # bioRxiv/medRxiv DOIs are fetched from the preprint server, others via Unpaywall
        return {"biorxiv": doi} if doi.startswith(("10.1101/", "10.64898/")) else {"doi": doi}
    if s.startswith(("http://", "https://")):
        return {"pdf_url": s}
    return {"pdf_path": os.path.abspath(os.path.expanduser(s))}


def _has_text(driver, paper_id: str) -> bool:
    with driver.session() as s:
        rec = s.run("MATCH (p:Paper {id: $id}) RETURN size(coalesce(p.raw_text, '')) AS n",
                    id=paper_id).single()
    return bool(rec and rec["n"])


def run_ingest(entry: dict, project_id: str, set_stage) -> dict:
    """The slow part, on a job thread: fetch, upload, summary, link."""
    driver = get_driver()
    set_stage("ingest (text, summary, claims, figures)")
    with httpx.Client() as client:
        # Short rate-limit backoff: the job should not sit for many minutes
        res = import_entry(client, api_headers(), driver, entry, project_id, attempts=2, backoff=30)
    res.pop("at", None)
    if res.get("id"):
        try:
            res["has_text"] = _has_text(driver, res["id"])
        except Exception:  # noqa: BLE001
            pass
    return res


def register(mcp: FastMCP):
    @mcp.tool()
    def upload_pdf(source: str, project: str = "", wait: bool = False) -> dict:
        """Add a paper WITH its PDF through the full upload pipeline (full text, Drive, AI
        summary, topics, claims, references, figures).

        Returns at once; poll upload_status every 20-30 s; never block on it. The ingest
        takes 2+ minutes and runs in the background. Answer: {job_id, status: queued|running,
        paper_id (when known), poll_with: "upload_status"}. The same file (sha256) or source
        again, while running or after done, returns that job (duplicate: true), no second
        paper. wait=True blocks until done (scripts only) and returns status (uploaded |
        already-in-library | already-complete | metadata-only | no-pdf | error), id, title.

        `source`: absolute PDF path under HOST_IMPORT_ROOT, PDF URL, arXiv id or DOI (bioRxiv
        from bioRxiv, others via Unpaywall, else metadata-only). `project`: name or id to
        link to. A paper already in the library with full text is only linked."""
        entry = entry_for(source)
        path = entry.get("pdf_path")
        if path and not os.path.isfile(path):
            hint = (f"Only files under {HOST_IMPORT_ROOT} are visible to the server."
                    if HOST_IMPORT_ROOT else "No host directory is mounted (HOST_IMPORT_ROOT unset).")
            return {"status": "error", "error": f"File not found: {path}. {hint}"}

        driver = get_driver()
        project_id = ""
        if project:
            project_id = project_id_for(driver, project)
            if not project_id:
                return {"status": "error", "error": f"Project not found: {project}"}

        key = f"sha256:{file_sha256(path)}" if path else f"src:{label(entry)}"
        paper_id = None
        try:
            known = find_complete(driver, entry) or find_any(driver, entry)
            paper_id = known["id"] if known else None
        except Exception:  # noqa: BLE001
            pass
        return start_upload(get_store(), key, lambda st: run_ingest(entry, project_id, st),
                            source=source, paper_id=paper_id, wait=wait,
                            url_base=settings.frontend_url)

    @mcp.tool()
    def upload_status(job_ids: list[str] = [], recent: int = 0) -> dict:
        """Status of upload_pdf jobs. Poll every 20-30 s; never block. `job_ids`: jobs to
        report; `recent`: also the last N jobs. Per job: status (queued | running | done |
        failed), stage, paper_id, url, has_text, error, elapsed_s, source, title. A job cut off
        by a server restart reads failed / interrupted: call upload_pdf again (paper is matched)."""
        store = get_store()
        base = settings.frontend_url
        jobs = []
        for jid in job_ids:
            j = store.get(jid)
            jobs.append(view(j, base) if j else {"job_id": jid, "status": "unknown",
                                                  "error": "no such job"})
        if recent:
            seen = {j["job_id"] for j in jobs}
            jobs += [view(j, base) for j in store.recent(min(recent, 100)) if j["job_id"] not in seen]
        return {"jobs": jobs}
