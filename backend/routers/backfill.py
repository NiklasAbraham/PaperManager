"""Batch backfill operations — apply AI enrichment to existing papers."""
import logging
import threading
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from db.connection import get_driver
from db.queries.papers import list_papers
from db.queries.topics import link_paper_topic
from services.auth import require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/backfill", tags=["backfill"], dependencies=[Depends(require_admin)])


@router.post("/topics")
def backfill_topics():
    """Run AI topic suggestion on every paper that currently has no topics."""
    from services.ai import suggest_topics

    driver = get_driver()
    papers = list_papers(driver, skip=0, limit=10_000)

    processed = skipped = errors = 0
    for paper in papers:
        # Check if paper already has topics
        with driver.session() as session:
            count = session.run(
                "MATCH (p:Paper {id: $id})-[:ABOUT]->(:Topic) RETURN count(*) AS c",
                id=paper["id"],
            ).single()["c"]
        if count > 0:
            skipped += 1
            continue

        try:
            topics = suggest_topics(
                title=paper.get("title", ""),
                abstract=paper.get("abstract", "") or "",
                summary=paper.get("summary", "") or "",
            )
            for name in topics:
                if name:
                    link_paper_topic(driver, paper["id"], name)
            processed += 1
            log.info("Backfill topics | paper=%s | topics=%s", paper["id"], topics)
        except Exception as exc:
            log.warning("Backfill topics error | paper=%s | %s", paper["id"], exc)
            errors += 1

    return {"processed": processed, "skipped": skipped, "errors": errors}


@router.post("/summary")
def backfill_summary():
    """Generate AI summaries for papers that have raw text but no summary yet."""
    from services.ai import summarize_paper
    from db.queries.papers import update_paper

    driver = get_driver()
    papers = list_papers(driver, skip=0, limit=10_000)

    processed = skipped = errors = 0
    for paper in papers:
        if paper.get("summary"):
            skipped += 1
            continue
        raw_text = paper.get("raw_text", "") or ""
        if not raw_text.strip():
            skipped += 1
            continue

        try:
            summary = summarize_paper(raw_text, paper.get("title", ""))
            update_paper(driver, paper["id"], {"summary": summary})
            processed += 1
            log.info("Backfill summary | paper=%s", paper["id"])
        except Exception as exc:
            log.warning("Backfill summary error | paper=%s | %s", paper["id"], exc)
            errors += 1

    return {"processed": processed, "skipped": skipped, "errors": errors}


@router.post("/figures")
def backfill_figures(caption_method: str = "ollama"):
    """Extract figures for papers that have a PDF on Drive but no figures yet."""
    from services.figure_extractor import extract_figures
    from services.drive import download_pdf, upload_image
    from db.queries.figures import create_figure, list_figures

    driver = get_driver()
    papers = list_papers(driver, skip=0, limit=10_000)

    processed = skipped = errors = 0
    for paper in papers:
        if not paper.get("drive_file_id"):
            skipped += 1
            continue
        existing = list_figures(driver, paper["id"])
        if existing:
            skipped += 1
            continue

        try:
            pdf_bytes = download_pdf(paper["drive_file_id"])
            figs = extract_figures(pdf_bytes, caption_method=caption_method)
            for i, fig in enumerate(figs):
                fig_filename = f"{paper['id']}_p{fig['page_number']}_{i+1}.png"
                fig_drive_id = upload_image(fig["image_bytes"], fig_filename)
                create_figure(driver, {
                    "paper_id": paper["id"],
                    "figure_number": fig["figure_number"],
                    "caption": fig["caption"],
                    "drive_file_id": fig_drive_id,
                    "page_number": fig["page_number"],
                })
            processed += 1
            log.info("Backfill figures | paper=%s | count=%d", paper["id"], len(figs))
        except Exception as exc:
            log.warning("Backfill figures error | paper=%s | %s", paper["id"], exc)
            errors += 1

    return {"processed": processed, "skipped": skipped, "errors": errors}


@router.post("/claims")
def backfill_claims():
    """Extract claims for papers that have raw text but no Claim nodes yet."""
    from services.ai import extract_claims
    from db.queries.claims import create_claims

    driver = get_driver()
    with driver.session() as session:
        rows = session.run(
            "MATCH (p:Paper) WHERE p.raw_text IS NOT NULL AND NOT (p)-[:HAS_CLAIM]->() "
            "RETURN p.id AS id, p.title AS title, p.raw_text AS raw_text"
        )
        candidates = [dict(r) for r in rows]

    processed = skipped = errors = 0
    for paper in candidates:
        raw_text = paper.get("raw_text") or ""
        if not raw_text.strip():
            skipped += 1
            continue
        try:
            claims_data = extract_claims(raw_text, paper.get("title", ""), model="litellm")
            if claims_data:
                create_claims(driver, paper["id"], claims_data)
                log.info("Backfill claims | paper=%s | count=%d", paper["id"], len(claims_data))
            processed += 1
        except Exception as exc:
            log.warning("Backfill claims error | paper=%s | %s", paper["id"], exc)
            errors += 1

    return {"processed": processed, "skipped": skipped, "errors": errors}


@router.post("/embeddings")
def backfill_embeddings():
    """Generate and store vector embeddings for papers that do not have one yet."""
    from services.embeddings import embed_paper

    driver = get_driver()
    with driver.session() as session:
        rows = session.run(
            "MATCH (p:Paper) WHERE p.embedding IS NULL "
            "AND (p.abstract IS NOT NULL OR p.summary IS NOT NULL) "
            "RETURN p.id AS id, p.title AS title, p.abstract AS abstract, p.summary AS summary"
        )
        candidates = [dict(r) for r in rows]

    processed = skipped = errors = 0
    for paper in candidates:
        if not paper.get("title"):
            skipped += 1
            continue
        try:
            embedding = embed_paper(
                title=paper.get("title", ""),
                abstract=paper.get("abstract", "") or "",
                summary=paper.get("summary", "") or "",
            )
            with driver.session() as session:
                session.run(
                    "MATCH (p:Paper {id: $id}) SET p.embedding = $emb",
                    id=paper["id"],
                    emb=embedding,
                )
            processed += 1
            log.info("Backfill embedding | paper=%s", paper["id"])
        except Exception as exc:
            log.warning("Backfill embedding error | paper=%s | %s", paper["id"], exc)
            errors += 1

    return {"processed": processed, "skipped": skipped, "errors": errors}


# Largest batch one request may process: the route is synchronous like the others here, and a
# gateway gives up on a long request. Use scripts/backfill_abstracts.py for the whole library.
ABSTRACTS_ROUTE_DEFAULT_LIMIT = 100
ABSTRACTS_ROUTE_MAX_LIMIT = 500
_abstracts_lock = threading.Lock()


class AbstractBackfillRequest(BaseModel):
    dry_run: bool = True
    limit: int | None = Field(None, ge=1, le=ABSTRACTS_ROUTE_MAX_LIMIT)
    include_stubs: bool = False
    sources: list[str] | None = None
    title_search: bool = False


@router.post("/abstracts")
def backfill_abstracts(body: AbstractBackfillRequest | None = None):
    """Fill missing abstracts from OpenAlex, Semantic Scholar, arXiv and Crossref.

    Dry run unless ``dry_run`` is false. Returns counts, per-source statistics, error messages
    and at most 50 sample paper ids (no titles); the full per-paper report is the CLI's."""
    from services import abstract_backfill

    body = body or AbstractBackfillRequest()
    try:
        abstract_backfill.normalise_sources(body.sources)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not _abstracts_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="An abstract backfill is already running")
    try:
        report = abstract_backfill.run_backfill(
            get_driver(), dry_run=body.dry_run, limit=body.limit or ABSTRACTS_ROUTE_DEFAULT_LIMIT,
            include_stubs=body.include_stubs, sources=body.sources, title_search=body.title_search)
    finally:
        _abstracts_lock.release()
    return abstract_backfill.summarize_for_api(report)


# Like the abstracts route: synchronous, so one request is bounded. The background refresher and
# scripts/backfill_citations.py cover the whole library.
CITATIONS_ROUTE_DEFAULT_LIMIT = 500
CITATIONS_ROUTE_MAX_LIMIT = 3000


class CitationBackfillRequest(BaseModel):
    dry_run: bool = True
    limit: int | None = Field(None, ge=1, le=CITATIONS_ROUTE_MAX_LIMIT)
    stale_days: int = Field(30, ge=0, le=3650)
    all: bool = False
    title_search: bool = False
    title_limit: int = Field(100, ge=0, le=1000)


@router.post("/citations")
def backfill_citations(body: CitationBackfillRequest | None = None):
    """Look up citation counts (OpenAlex, Semantic Scholar) of papers never counted or counted more
    than ``stale_days`` ago. Dry run unless ``dry_run`` is false; returns counts, per-source
    statistics, errors and at most 50 ``{id, outcome, count}`` samples."""
    from services import citation_counts

    body = body or CitationBackfillRequest()
    if not citation_counts.run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A citation count run is already going")
    try:
        report = citation_counts.run(
            get_driver(), dry_run=body.dry_run, limit=body.limit or CITATIONS_ROUTE_DEFAULT_LIMIT,
            stale_days=body.stale_days, all_papers=body.all, title_search=body.title_search,
            title_limit=body.title_limit)
    finally:
        citation_counts.run_lock.release()
    return citation_counts.summarize_for_api(report)


@router.get("/citations")
def citation_status():
    """How many papers have a count, how many were looked up, and the last background pass."""
    from services import citation_counts

    return {**citation_counts.stats(get_driver()), "refresher": citation_counts.enabled()}
