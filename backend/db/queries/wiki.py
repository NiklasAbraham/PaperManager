"""Project wiki (.specs/024_project_wiki.md): an LLM-written, multi-page markdown wiki per project.

(:Project)-[:HAS_WIKI]->(w:Wiki)-[:HAS_PAGE]->(pg:WikiPage)
(pg)-[:CITES_PAPER]->(:Paper)          papers the page cites
(pg)-[:LINKS_TO]->(:WikiPage)          [[wikilinks]] between pages
(w)-[:INGESTED {at}]->(:Paper)         papers already compiled into the wiki
(w)-[:HAS_INBOX]->(:WikiInbox)         chat answers / reports waiting to be filed in

Wiki holds the job state (status, stage, progress, error), the model and the owner (the user
the background job runs as). WikiPage carries project_id and slug so a page is found directly.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from neo4j import Driver

ACTIVE = ("queued", "running")
INTERRUPTED = "Interrupted by a server restart"
_PAGE_FIELDS = (
    "pg.id AS id, pg.slug AS slug, pg.kind AS kind, pg.title AS title, pg.summary AS summary, "
    "pg.updated_at AS updated_at, pg.created_at AS created_at, pg.human_edited_at AS human_edited_at, "
    "pg.edited_by AS edited_by, pg.previous_markdown IS NOT NULL AS has_previous, "
    "COUNT { (pg)-[:CITES_PAPER]->() } AS source_count"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- wiki state

def get_wiki(driver: Driver, project_id: str) -> dict | None:
    with driver.session() as session:
        rec = session.run(
            """
            MATCH (:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki)
            RETURN w {.*, ingested: COUNT { (w)-[:INGESTED]->() },
                          inbox: COUNT { (w)-[:HAS_INBOX]->() }} AS w
            """,
            pid=project_id,
        ).single()
    return dict(rec["w"]) if rec else None


def ensure_wiki(driver: Driver, project_id: str, owner: str, model: str) -> dict:
    """Create the project's Wiki if missing; set its owner and model either way."""
    with driver.session() as session:
        session.run(
            """
            MATCH (proj:Project {id: $pid})
            MERGE (proj)-[:HAS_WIKI]->(w:Wiki)
            ON CREATE SET w.id = $id, w.project_id = $pid, w.status = 'idle', w.stage = '',
                          w.progress = 0, w.error = '', w.created_at = $now
            SET w.owner = $owner, w.model = $model, w.updated_at = $now
            """,
            pid=project_id,
            id=str(uuid.uuid4()),
            owner=owner,
            model=model,
            now=_now(),
        )
    return get_wiki(driver, project_id) or {}


def set_state(driver: Driver, project_id: str, **fields) -> None:
    """Update job fields on the Wiki node (status, stage, progress, error, ...)."""
    fields["updated_at"] = _now()
    with driver.session() as session:
        session.run(
            "MATCH (:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki) SET w += $fields",
            pid=project_id,
            fields=fields,
        )


def fail_interrupted(driver: Driver) -> int:
    """At startup: jobs a restart cut off become 'interrupted' (the sweeper resumes them)."""
    with driver.session() as session:
        rec = session.run(
            "MATCH (w:Wiki) WHERE w.status IN $active "
            "SET w.status = 'interrupted', w.error = $msg, w.updated_at = $now RETURN count(w) AS n",
            active=list(ACTIVE),
            msg=INTERRUPTED,
            now=_now(),
        ).single()
    return int(rec["n"]) if rec else 0


# --------------------------------------------------------------------------- pages

def list_pages(driver: Driver, project_id: str) -> list[dict]:
    """Every page of the project's wiki, without its markdown."""
    with driver.session() as session:
        result = session.run(
            f"MATCH (pg:WikiPage {{project_id: $pid}}) RETURN {_PAGE_FIELDS} ORDER BY pg.kind, pg.title",
            pid=project_id,
        )
        return [dict(r) for r in result]


def get_page(driver: Driver, project_id: str, slug: str) -> dict | None:
    """One page with its markdown, the papers it cites and the pages that link to it."""
    with driver.session() as session:
        rec = session.run(
            f"""
            MATCH (pg:WikiPage {{project_id: $pid, slug: $slug}})
            RETURN {_PAGE_FIELDS}, pg.markdown AS markdown,
                   [(pg)-[:CITES_PAPER]->(p:Paper) | {{id: p.id, title: p.title, year: p.year}}] AS papers,
                   [(o:WikiPage)-[:LINKS_TO]->(pg) | {{slug: o.slug, title: o.title}}] AS backlinks
            """,
            pid=project_id,
            slug=slug,
        ).single()
    return dict(rec) if rec else None


def pages_with_markdown(driver: Driver, project_id: str) -> list[dict]:
    """Every page with its markdown (chat context, export, the pipeline)."""
    with driver.session() as session:
        result = session.run(
            f"MATCH (pg:WikiPage {{project_id: $pid}}) RETURN {_PAGE_FIELDS}, pg.markdown AS markdown "
            "ORDER BY pg.kind, pg.title",
            pid=project_id,
        )
        return [dict(r) for r in result]


def save_page(
    driver: Driver,
    project_id: str,
    page: dict,
    *,
    cited_ids: list[str],
    link_slugs: list[str],
    edited_by: str | None = None,
) -> None:
    """Create or replace a page; the replaced text is kept as previous_markdown.

    ``page``: slug, kind, title, summary, markdown. ``edited_by`` marks a human edit, which
    sets human_edited_at; an LLM write leaves that mark alone, so later updates keep honouring
    the edit. CITES_PAPER and LINKS_TO are rewritten from ``cited_ids`` and ``link_slugs``.
    """
    now = _now()
    with driver.session() as session:
        session.execute_write(
            _save_page_tx, project_id, page, cited_ids, link_slugs, edited_by, now
        )


def _save_page_tx(tx, project_id, page, cited_ids, link_slugs, edited_by, now):
    tx.run(
        """
        MATCH (:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki)
        MERGE (pg:WikiPage {project_id: $pid, slug: $slug})
        ON CREATE SET pg.id = $id, pg.created_at = $now
        MERGE (w)-[:HAS_PAGE]->(pg)
        WITH pg, pg.markdown AS old
        SET pg.previous_markdown = CASE WHEN old IS NOT NULL AND old <> $markdown THEN old
                                        ELSE pg.previous_markdown END,
            pg.kind = $kind, pg.title = $title, pg.summary = $summary, pg.markdown = $markdown,
            pg.updated_at = $now,
            pg.human_edited_at = CASE WHEN $edited_by IS NULL THEN pg.human_edited_at ELSE $now END,
            pg.edited_by = coalesce($edited_by, pg.edited_by)
        WITH pg
        OPTIONAL MATCH (pg)-[r:CITES_PAPER|LINKS_TO]->()
        DELETE r
        """,
        pid=project_id,
        slug=page["slug"],
        id=str(uuid.uuid4()),
        kind=page.get("kind") or "concept",
        title=page.get("title") or page["slug"],
        summary=page.get("summary") or "",
        markdown=page.get("markdown") or "",
        edited_by=edited_by,
        now=now,
    )
    tx.run(
        """
        MATCH (pg:WikiPage {project_id: $pid, slug: $slug})
        UNWIND $ids AS pid MATCH (p:Paper {id: pid}) MERGE (pg)-[:CITES_PAPER]->(p)
        """,
        pid=project_id,
        slug=page["slug"],
        ids=cited_ids,
    )
    tx.run(
        """
        MATCH (pg:WikiPage {project_id: $pid, slug: $slug})
        UNWIND $slugs AS s MATCH (o:WikiPage {project_id: $pid, slug: s}) WHERE o <> pg
        MERGE (pg)-[:LINKS_TO]->(o)
        """,
        pid=project_id,
        slug=page["slug"],
        slugs=link_slugs,
    )


def restore_page(driver: Driver, project_id: str, slug: str) -> bool:
    """Swap the page's markdown with its previous version. False when there is none."""
    with driver.session() as session:
        rec = session.run(
            """
            MATCH (pg:WikiPage {project_id: $pid, slug: $slug}) WHERE pg.previous_markdown IS NOT NULL
            WITH pg, pg.markdown AS current
            SET pg.markdown = pg.previous_markdown, pg.previous_markdown = current, pg.updated_at = $now
            RETURN count(pg) AS n
            """,
            pid=project_id,
            slug=slug,
            now=_now(),
        ).single()
    return bool(rec and rec["n"])


def relink_all(driver: Driver, project_id: str, links: dict[str, list[str]]) -> None:
    """Rewrite LINKS_TO for every page (slug -> linked slugs): pages created later resolve too."""
    with driver.session() as session:
        session.run(
            """
            MATCH (pg:WikiPage {project_id: $pid})-[r:LINKS_TO]->() DELETE r
            """,
            pid=project_id,
        )
        session.run(
            """
            UNWIND keys($links) AS src
            MATCH (pg:WikiPage {project_id: $pid, slug: src})
            UNWIND $links[src] AS dst
            MATCH (o:WikiPage {project_id: $pid, slug: dst}) WHERE o <> pg
            MERGE (pg)-[:LINKS_TO]->(o)
            """,
            pid=project_id,
            links=links,
        )


def reset_for_rebuild(driver: Driver, project_id: str) -> int:
    """Delete the LLM-only pages (human-edited pages and the log stay) and forget what was
    ingested, so every paper is compiled again. Returns the number of pages deleted."""
    with driver.session() as session:
        rec = session.run(
            """
            MATCH (:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki)
            OPTIONAL MATCH (w)-[i:INGESTED]->()
            DELETE i
            WITH DISTINCT w
            OPTIONAL MATCH (w)-[:HAS_PAGE]->(pg:WikiPage)
            WHERE pg.human_edited_at IS NULL AND pg.kind <> 'log'
            DETACH DELETE pg
            RETURN count(pg) AS n
            """,
            pid=project_id,
        ).single()
    return int(rec["n"]) if rec else 0


def delete_wiki(driver: Driver, project_id: str) -> None:
    """Remove the wiki, its pages and inbox (used when the project is deleted)."""
    with driver.session() as session:
        session.run(
            """
            MATCH (w:Wiki {project_id: $pid})
            OPTIONAL MATCH (w)-[:HAS_PAGE|HAS_INBOX]->(n)
            WITH w, collect(n) AS nodes
            FOREACH (x IN nodes | DETACH DELETE x)
            DETACH DELETE w
            """,
            pid=project_id,
        )


# --------------------------------------------------------------------------- papers to compile

def pending_papers(driver: Driver, project_id: str, ready_before: str | None = None) -> list[str]:
    """Ids of project papers not yet compiled into the wiki, oldest publication first.

    Reference stubs are skipped. With ``ready_before`` (ISO time), a paper without a summary
    waits until it is older than that (its upload pipeline may still be writing one).
    """
    with driver.session() as session:
        result = session.run(
            """
            MATCH (proj:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki)
            MATCH (p:Paper)-[:IN_PROJECT]->(proj)
            WHERE NOT (w)-[:INGESTED]->(p)
              AND NOT EXISTS { (p)-[:TAGGED]->(:Tag {name: 'from-references'}) }
              AND ($ready_before IS NULL OR coalesce(p.summary, '') <> ''
                   OR coalesce(p.created_at, '') < $ready_before)
            RETURN p.id AS id ORDER BY coalesce(p.year, 0) ASC, p.title ASC
            """,
            pid=project_id,
            ready_before=ready_before,
        )
        return [r["id"] for r in result]


def mark_ingested(driver: Driver, project_id: str, paper_ids: list[str]) -> None:
    with driver.session() as session:
        session.run(
            """
            MATCH (:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki)
            UNWIND $ids AS id MATCH (p:Paper {id: id})
            MERGE (w)-[i:INGESTED]->(p) SET i.at = $now
            """,
            pid=project_id,
            ids=paper_ids,
            now=_now(),
        )


def wikis_needing_work(driver: Driver, ready_before: str) -> list[str]:
    """Project ids whose wiki is idle (done, idle or interrupted) and has inbox items or
    uncompiled, ready papers. Failed wikis wait for a manual build."""
    with driver.session() as session:
        result = session.run(
            """
            MATCH (proj:Project)-[:HAS_WIKI]->(w:Wiki)
            WHERE w.status IN ['idle', 'done', 'interrupted']
              AND (EXISTS { (w)-[:HAS_INBOX]->() }
                   OR EXISTS {
                     MATCH (p:Paper)-[:IN_PROJECT]->(proj)
                     WHERE NOT (w)-[:INGESTED]->(p)
                       AND NOT EXISTS { (p)-[:TAGGED]->(:Tag {name: 'from-references'}) }
                       AND (coalesce(p.summary, '') <> '' OR coalesce(p.created_at, '') < $ready_before)
                   })
            RETURN proj.id AS id
            """,
            ready_before=ready_before,
        )
        return [r["id"] for r in result]


# --------------------------------------------------------------------------- inbox

def add_inbox(driver: Driver, project_id: str, item: dict) -> dict:
    """Queue a chat answer or report (title, markdown, origin, origin_id, by) to be filed in."""
    props = {
        "id": str(uuid.uuid4()),
        "title": item.get("title") or "",
        "markdown": item.get("markdown") or "",
        "origin": item.get("origin") or "chat",
        "origin_id": item.get("origin_id") or "",
        "by": item.get("by") or "",
        "created_at": _now(),
    }
    with driver.session() as session:
        session.run(
            "MATCH (:Project {id: $pid})-[:HAS_WIKI]->(w:Wiki) CREATE (w)-[:HAS_INBOX]->(:WikiInbox $props)",
            pid=project_id,
            props=props,
        )
    return props


def next_inbox(driver: Driver, project_id: str) -> dict | None:
    with driver.session() as session:
        rec = session.run(
            """
            MATCH (:Project {id: $pid})-[:HAS_WIKI]->(:Wiki)-[:HAS_INBOX]->(i:WikiInbox)
            RETURN i {.*} AS i ORDER BY i.created_at ASC LIMIT 1
            """,
            pid=project_id,
        ).single()
    return dict(rec["i"]) if rec else None


def delete_inbox(driver: Driver, item_id: str) -> None:
    with driver.session() as session:
        session.run("MATCH (i:WikiInbox {id: $id}) DETACH DELETE i", id=item_id)
