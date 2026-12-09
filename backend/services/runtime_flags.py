"""Switches an admin can flip at runtime, kept in the graph as ``(:AppFlag {key, value})``.

The environment gives a flag its default; a stored value overrides it until it is cleared. Reads are
cached for ``TTL`` seconds so a model picker can ask on every request.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

from db.connection import get_driver

log = logging.getLogger(__name__)

TTL = 5.0
_lock = threading.Lock()
_cache: dict[str, tuple[float, bool | None]] = {}


def stored(key: str) -> bool | None:
    """The stored value of ``key``, or None when nobody set it (or the database cannot be read)."""
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL:
            return hit[1]
    value: bool | None = None
    try:
        with get_driver().session() as s:
            rec = s.run("MATCH (f:AppFlag {key: $k}) RETURN f.value AS v", k=key).single()
            if rec is not None and rec["v"] is not None:
                value = bool(rec["v"])
    except Exception as exc:  # noqa: BLE001 — a flag that cannot be read falls back to its default
        log.warning("flag %s not read: %s", key, exc)
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value


def get(key: str, default: bool) -> bool:
    value = stored(key)
    return default if value is None else value


def set_flag(key: str, value: bool | None, user: str) -> None:
    """Store ``value`` (None clears the override and returns to the environment's default)."""
    with get_driver().session() as s:
        if value is None:
            s.run("MATCH (f:AppFlag {key: $k}) DELETE f", k=key)
        else:
            s.run(
                "MERGE (f:AppFlag {key: $k}) SET f.value = $v, f.updated_by = $u, f.updated_at = $t",
                k=key, v=bool(value), u=user, t=datetime.now(timezone.utc).isoformat(),
            )
    with _lock:
        _cache.pop(key, None)
