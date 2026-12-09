"""The Inkling switch: is the own-GPU model offered to wikis and reports (.specs/025_inkling_model.md)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from config import settings
from routers.wiki import is_admin
from services import runtime_flags
from services.auth import get_current_user
from services.reports import llm

log = logging.getLogger(__name__)
router = APIRouter(prefix="/system/inkling", tags=["system"], dependencies=[Depends(get_current_user)])



class SwitchBody(BaseModel):
    enabled: bool | None = None   # None clears the override: back to INKLING_ENABLED


def _state() -> dict:
    stored = runtime_flags.stored(llm.INKLING_FLAG)
    return {
        "enabled": llm.inkling_enabled(),
        "default": settings.inkling_enabled,
        "override": stored,
        "configured": llm.inkling_configured(),
        "model": settings.inkling_model,
        "reachable": llm.inkling_reachable(),
    }


@router.get("")
def get_state(user: str = Depends(get_current_user)) -> dict:
    return {**_state(), "can_switch": is_admin(user)}


@router.put("")
def switch(body: SwitchBody, user: str = Depends(get_current_user)) -> dict:
    """Turn Inkling on or off for everybody (admins; the owner counts), or clear the override."""
    if not is_admin(user):
        raise HTTPException(status_code=403, detail="Only an admin can switch Inkling")
    runtime_flags.set_flag(llm.INKLING_FLAG, body.enabled, user)
    log.info("Inkling switch set to %s by %s", body.enabled, user)
    return {**_state(), "can_switch": True}
