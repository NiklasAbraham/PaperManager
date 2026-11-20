"""Overlays of the topic map explorer (.specs/017_dashboard.md, "Map explorer").

    GET  /stats/topic-map/overlay/feed    stored feed candidates at projected map positions (404 with the feed off)
    POST /stats/topic-map/overlay/query   one pasted text at its projected position, with its nearest papers

Both read the cached layout and the library vectors; neither writes anything, and the pasted text is
neither stored nor logged. Positions are an approximation, see services/map_explorer.py.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator

from db.connection import get_driver
from routers.feed import require_enabled
from services import map_explorer as mx
from services import similar_search as ss
from services.auth import get_current_user

router = APIRouter(prefix="/stats/topic-map/overlay", tags=["stats"], dependencies=[Depends(get_current_user)])


def _floor(min_sim: float | None) -> float | None:
    """The caller's floor, or None: the service then derives one from the library's vectors
    (services.map_explorer.default_floor)."""
    return None if min_sim is None else float(min_sim)


@router.get("/feed", dependencies=[Depends(require_enabled)])
def overlay_feed(
    days: int = Query(mx.DAYS_DEFAULT, ge=1, le=mx.DAYS_MAX, description="candidates published in the last N days"),
    k: int = Query(mx.K_DEFAULT, ge=1, le=mx.K_MAX, description="library neighbours a position is averaged over"),
    min_sim: float | None = Query(None, ge=0.0, le=1.0, description="cosine floor for a neighbour (default: derived from the library's vectors)"),
    min_score: float = Query(0.0, ge=0.0, le=1.0, description="digest score floor; needs a ranked digest, else ignored"),
    user: str = Depends(get_current_user),
) -> dict:
    """``{state, stale, days, k, min_sim, min_score, scoring, candidates, placed, not_placed, truncated, points}``.

    Each point: ``{id, x, y, t, a, d, s, u, lib, sc, nn}`` (title, authors, date, source, url, library paper id
    when already owned, score or null, nearest library paper). ``state`` is ``ready``, ``building`` (the map
    is being (re)computed: no points) or ``unavailable`` (no index or feed vectors yet), with a ``reason``."""
    return mx.feed_overlay(get_driver(), user, days=days, k=k, min_sim=_floor(min_sim), min_score=min_score)


class QueryBody(BaseModel):
    text: str = Field(..., max_length=ss.TEXT_MAX, description="a title and an abstract, or a description of the paper wanted")
    k: int = Field(mx.K_DEFAULT, ge=1, le=mx.K_MAX)
    top: int = Field(mx.TOP_DEFAULT, ge=1, le=mx.TOP_MAX, description="nearest library papers returned")
    min_sim: float | None = Field(None, ge=0.0, le=1.0)

    @field_validator("text")
    @classmethod
    def _length(cls, v: str) -> str:
        v = v.strip()
        if len(v) < ss.TEXT_MIN:
            raise ValueError(f"text must have at least {ss.TEXT_MIN} characters")
        return v


@router.post("/query")
def overlay_query(body: QueryBody) -> dict:
    """Embed the text like a stored paper and place it. ``{state, stale, placed, x, y, k, min_sim, mode, neighbours}``;
    ``neighbours`` are the ``top`` nearest library papers the caller may see (``id, score, x, y, title, year,
    status``). ``placed`` is false when no neighbour reaches the similarity floor. 200 with ``state: unavailable``
    and a ``reason`` while the embedding model is loading."""
    from services.conferences.embedder import embed_search_text, ready, remote_url

    if not (ready() or remote_url()):
        return {"state": "unavailable", "reason": "the embedding model is still loading; try again in a minute"}
    try:
        vec, mode = embed_search_text(body.text)
    except Exception:  # noqa: BLE001 — no model, no backend: say so, do not raise (the text is never logged)
        return {"state": "unavailable", "reason": "the text could not be embedded; is the embedding model available?"}
    out = mx.place_query(get_driver(), vec, k=body.k, min_sim=_floor(body.min_sim), top=body.top)
    if out.get("state") == "ready":
        out["mode"] = mode
    return out
