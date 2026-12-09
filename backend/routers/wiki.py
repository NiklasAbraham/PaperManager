"""HTTP API for project wikis (.specs/024_project_wiki.md): pages, edits, builds, filing in, export."""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from config import settings
from db.connection import get_driver
from db.queries import wiki as q
from db.queries.projects import get_project, get_user_project_role
from db.queries.visibility import can_see_project, is_admin as _is_named_admin
from services.auth import get_current_user
from services.reports import llm
from services.wiki import jobs
from services.wiki import markdown as wm

log = logging.getLogger(__name__)
router = APIRouter(prefix="/projects", tags=["wiki"], dependencies=[Depends(get_current_user)])

EDITABLE_KINDS = ("overview", "concept")
_WIKI_KEYS = (
    "status stage progress message error model owner created_at updated_at started_at finished_at ingested inbox"
).split()


class BuildBody(BaseModel):
    model: Literal["fast", "inkling", "claude", "claude-work"] = "fast"
    rebuild: bool = False


class PageEdit(BaseModel):
    markdown: str = Field(max_length=200_000)


class InboxItem(BaseModel):
    title: str = Field(default="", max_length=300)
    markdown: str = Field(min_length=1, max_length=200_000)
    origin: Literal["chat", "report"] = "chat"
    origin_id: str = Field(default="", max_length=100)


def is_admin(user: str) -> bool:
    """The admin account, or a user flagged admin in the database (as the project routes check)."""
    if _is_named_admin(user):
        return True
    try:
        from db.queries.users import is_user_admin

        return bool(is_user_admin(get_driver(), user))
    except Exception as exc:  # noqa: BLE001
        log.warning("admin check failed for %s: %s", user, exc)
        return False


def _project(project_id: str, user: str, write: bool = False) -> dict:
    """The project if the user may see it (and, with ``write``, change its wiki), else 404 / 403."""
    driver = get_driver()
    project = get_project(driver, project_id)
    if not project or not can_see_project(driver, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    if write and not is_admin(user) and get_user_project_role(driver, project_id, user) == "read":
        raise HTTPException(status_code=403, detail="You have read access to this project only")
    return project


def _wiki_summary(wiki: dict | None) -> dict | None:
    if not wiki:
        return None
    out = {k: wiki.get(k) for k in _WIKI_KEYS}
    for key in ("status", "stage", "message", "error", "model", "owner", "started_at", "finished_at"):
        out[key] = out[key] or ""
    for key in ("progress", "ingested", "inbox"):
        out[key] = int(out[key] or 0)
    return out


def _page_out(page: dict) -> dict:
    keys = "slug kind title summary updated_at created_at human_edited_at edited_by has_previous source_count".split()
    out = {k: page.get(k) for k in keys}
    out["summary"] = out["summary"] or ""
    out["source_count"] = int(out["source_count"] or 0)
    out["has_previous"] = bool(out["has_previous"])
    return out


def _page_or_404(project_id: str, slug: str) -> dict:
    page = q.get_page(get_driver(), project_id, slug)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return page


@router.get("/{project_id}/wiki")
def get_wiki(project_id: str, user: str = Depends(get_current_user)) -> dict:
    """The wiki's state, its pages (without text), how many papers wait, and the models."""
    _project(project_id, user)
    driver = get_driver()
    wiki = q.get_wiki(driver, project_id)
    can_edit = is_admin(user) or get_user_project_role(driver, project_id, user) != "read"
    return {
        "wiki": _wiki_summary(wiki),
        "pages": [_page_out(p) for p in wm.sort_pages(q.list_pages(driver, project_id))] if wiki else [],
        "pending": len(q.pending_papers(driver, project_id)) if wiki else 0,
        "running": jobs.is_running(project_id),
        "can_edit": can_edit,
        "auto": settings.wiki_auto,
        "models": llm.available_models(user),
        "default_model": llm.DEFAULT_MODEL,
    }


@router.get("/{project_id}/wiki/pages/{slug}")
def get_page(project_id: str, slug: str, user: str = Depends(get_current_user)) -> dict:
    """One page with its markdown, the papers it cites and the pages linking to it."""
    _project(project_id, user)
    page = _page_or_404(project_id, slug)
    out = _page_out(page)
    out["markdown"] = page.get("markdown") or ""
    out["papers"] = [p for p in page.get("papers") or [] if p.get("id")]
    out["backlinks"] = [b for b in page.get("backlinks") or [] if b.get("slug")]
    return out


@router.put("/{project_id}/wiki/pages/{slug}")
def edit_page(project_id: str, slug: str, body: PageEdit, user: str = Depends(get_current_user)) -> dict:
    """Save a hand edit. The LLM keeps the edited text when it updates the page later."""
    _project(project_id, user, write=True)
    page = _page_or_404(project_id, slug)
    if page.get("kind") not in EDITABLE_KINDS:
        raise HTTPException(status_code=409, detail="The index and the log are written by the app, not by hand")
    if jobs.is_running(project_id):
        raise HTTPException(status_code=409, detail="The wiki is being updated; save again when it has finished")
    md = wm.normalise_wikilinks(body.markdown.strip())
    q.save_page(
        get_driver(),
        project_id,
        {"slug": slug, "kind": page["kind"], "title": page.get("title"), "summary": page.get("summary"), "markdown": md},
        cited_ids=wm.cited_ids(md),
        link_slugs=wm.wikilinks(md),
        edited_by=user,
    )
    return get_page(project_id, slug, user)


@router.post("/{project_id}/wiki/pages/{slug}/restore")
def restore_page(project_id: str, slug: str, user: str = Depends(get_current_user)) -> dict:
    """Swap the page with its previous version (undo the last edit or update)."""
    _project(project_id, user, write=True)
    _page_or_404(project_id, slug)
    if jobs.is_running(project_id):
        raise HTTPException(status_code=409, detail="The wiki is being updated; try again when it has finished")
    if not q.restore_page(get_driver(), project_id, slug):
        raise HTTPException(status_code=409, detail="This page has no previous version")
    page = q.get_page(get_driver(), project_id, slug) or {}
    md = page.get("markdown") or ""
    q.save_page(  # rewrite the citation and link edges for the restored text
        get_driver(),
        project_id,
        {"slug": slug, "kind": page.get("kind"), "title": page.get("title"), "summary": page.get("summary"),
         "markdown": md},
        cited_ids=wm.cited_ids(md),
        link_slugs=wm.wikilinks(md),
    )
    return get_page(project_id, slug, user)


@router.post("/{project_id}/wiki/build", status_code=status.HTTP_202_ACCEPTED)
def build(project_id: str, body: BuildBody | None = None, user: str = Depends(get_current_user)) -> dict:
    """Build or update the wiki (compile every paper not in it yet); ``rebuild`` starts over.

    The caller becomes the wiki's owner: background updates run as them, with their model choice.
    """
    body = body or BuildBody()
    _project(project_id, user, write=True)
    chosen = next((m for m in llm.available_models(user) if m["id"] == body.model), None)
    if not chosen or not chosen["available"]:
        raise HTTPException(status_code=422, detail=f"The model '{body.model}' is not available")
    if jobs.is_running(project_id):
        raise HTTPException(status_code=409, detail="The wiki is already being updated")
    driver = get_driver()
    q.ensure_wiki(driver, project_id, user, body.model)
    jobs.start(project_id, rebuild=body.rebuild, manual=True)
    return get_wiki(project_id, user)


@router.post("/{project_id}/wiki/cancel")
def cancel(project_id: str, user: str = Depends(get_current_user)) -> dict:
    """Stop the running update after its current step."""
    _project(project_id, user, write=True)
    jobs.cancel(project_id)
    return get_wiki(project_id, user)


@router.post("/{project_id}/wiki/inbox", status_code=status.HTTP_202_ACCEPTED)
def file_in(project_id: str, body: InboxItem, user: str = Depends(get_current_user)) -> dict:
    """Queue a chat answer or report to be worked into the wiki ("Save to wiki")."""
    project = _project(project_id, user, write=True)
    driver = get_driver()
    if not q.get_wiki(driver, project_id):
        raise HTTPException(
            status_code=409, detail=f"“{project.get('name')}” has no wiki yet. Build it on the project's wiki page first."
        )
    item = q.add_inbox(driver, project_id, {**body.model_dump(), "by": user})
    started = jobs.start(project_id, manual=True)
    return {"id": item["id"], "project_id": project_id, "project_name": project.get("name") or "",
            "started": started}


@router.get("/{project_id}/wiki/export")
def export(project_id: str, user: str = Depends(get_current_user)) -> Response:
    """The wiki as an Obsidian vault: a zip of markdown files with front matter."""
    project = _project(project_id, user)
    pages = q.pages_with_markdown(get_driver(), project_id)
    if not pages:
        raise HTTPException(status_code=404, detail="This project has no wiki pages yet")
    data = wm.vault_zip(project.get("name") or "project", pages, settings.frontend_url)
    name = wm.slugify(project.get("name") or "project") + "-wiki.zip"
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
