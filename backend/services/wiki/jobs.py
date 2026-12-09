"""Background wiki jobs: one per project at a time, at most ``MAX_PARALLEL`` across projects,
plus the sweeper that keeps built wikis up to date (``WIKI_AUTO``)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

from config import settings
from db.queries import wiki as q

log = logging.getLogger(__name__)

MAX_PARALLEL = 2
SWEEP_INTERVAL_S = 600

_lock = threading.Lock()
_events: dict[str, threading.Event] = {}
_slots = threading.Semaphore(MAX_PARALLEL)


def is_running(project_id: str) -> bool:
    with _lock:
        return project_id in _events


def _worker(project_id: str, event: threading.Event, rebuild: bool, manual: bool) -> None:
    from db.connection import get_driver
    from services.wiki import pipeline

    try:
        with _slots:
            if event.is_set():
                q.set_state(get_driver(), project_id, status="cancelled", stage="cancelled", message="Stopped")
                return
            pipeline.run_wiki(project_id, rebuild=rebuild, manual=manual, cancel_event=event)
    except Exception:  # noqa: BLE001 — run_wiki does not raise, but a thread must never die loudly
        log.exception("wiki job %s crashed", project_id)
    finally:
        with _lock:
            _events.pop(project_id, None)


def start(project_id: str, *, rebuild: bool = False, manual: bool = True) -> bool:
    """Start a job for the project's wiki; False when one is already running for it."""
    from db.connection import get_driver

    with _lock:
        if project_id in _events:
            return False
        event = threading.Event()
        _events[project_id] = event
    q.set_state(get_driver(), project_id, status="queued", stage="queued", progress=0, error="", message="Queued")
    threading.Thread(
        target=_worker, args=(project_id, event, rebuild, manual), name=f"wiki-{project_id[:8]}", daemon=True
    ).start()
    return True


def cancel(project_id: str) -> bool:
    with _lock:
        event = _events.get(project_id)
    if event is None:
        return False
    event.set()
    return True


def recover_interrupted(driver) -> int:
    try:
        count = q.fail_interrupted(driver)
    except Exception:  # noqa: BLE001 — never block the startup
        log.exception("could not recover interrupted wiki jobs")
        return 0
    if count:
        log.warning("%d wiki job(s) were interrupted by a restart; the sweeper resumes them", count)
    return count


def sweep_once() -> int:
    """Start a job for every built wiki with new papers or filed answers; return how many."""
    from db.connection import get_driver
    from services.wiki.pipeline import SUMMARY_GRACE

    ready_before = (datetime.now(timezone.utc) - SUMMARY_GRACE).isoformat()
    started = 0
    for project_id in q.wikis_needing_work(get_driver(), ready_before):
        if start(project_id, manual=False):
            log.info("Wiki auto-update: project %s", project_id)
            started += 1
    return started


def _sweep_forever() -> None:
    time.sleep(90)  # let startup finish
    from services import heartbeat

    while True:
        ok, error = True, None
        try:
            sweep_once()
        except Exception as exc:  # noqa: BLE001 — never kill the sweeper
            log.exception("Wiki sweep failed")
            ok, error = False, f"{type(exc).__name__}: {exc}"
        heartbeat.beat("wiki-sweeper", ok=ok, error=error, interval_s=SWEEP_INTERVAL_S)
        time.sleep(SWEEP_INTERVAL_S)


def start_sweeper() -> None:
    """Keep built wikis up to date in the background (WIKI_AUTO=false turns it off)."""
    if settings.wiki_auto:
        threading.Thread(target=_sweep_forever, name="wiki-sweeper", daemon=True).start()
        log.info("Wiki auto-update on (every %ds)", SWEEP_INTERVAL_S)
