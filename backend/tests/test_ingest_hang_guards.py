"""Guards against the 14 Dec 2026 upload-queue hang.

An unreachable Claude Work proxy held one paper's reference extraction for over an
hour inside the single-slot preanalyze queue, and statuses left on disk by a
restart kept files at "running" until the 24 h TTL.
"""
import time

import httpx
import pytest

from services import ingest_analysis_cache as ana
from services import ingest_preprocess_cache as pre
from services import references as refs


@pytest.fixture
def cache_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(ana, "_CACHE_ROOT", tmp_path / "ana")
    monkeypatch.setattr(pre, "_CACHE_ROOT", tmp_path / "pre", raising=False)
    monkeypatch.setattr(ana, "_live", set())
    monkeypatch.setattr(pre, "_live", set())
    return tmp_path


def test_orphaned_running_status_reads_as_interrupted(cache_dirs):
    ana._write_status("k-orphan", "running")
    st = ana.get_status("k-orphan")
    assert st["status"] == "error"
    assert "restart" in st["error"]


def test_live_running_status_is_reported_as_running(cache_dirs):
    ana._write_status("k-live", "running")
    ana._live.add("k-live")
    assert ana.get_status("k-live")["status"] == "running"


def test_orphaned_status_is_restarted(cache_dirs, monkeypatch):
    started = []
    monkeypatch.setattr(ana, "_run_analysis", lambda key: started.append(key))
    key = ana.analysis_cache_key(b"%PDF-orphan")
    ana._write_status(key, "running")
    out = ana.ensure_started(b"%PDF-orphan")
    for _ in range(50):
        if started:
            break
        time.sleep(0.01)
    assert out["status"] == "pending"
    assert started == [key]


def test_preprocess_orphan_reads_as_interrupted(cache_dirs):
    pre._write_status("p-orphan", "pending")
    assert pre.get_status("p-orphan")["status"] == "error"


def test_unreachable_detects_wrapped_connect_timeout():
    try:
        try:
            raise httpx.ConnectTimeout("timed out")
        except httpx.ConnectTimeout as inner:
            raise RuntimeError("Request timed out.") from inner
    except RuntimeError as exc:
        assert refs._unreachable(exc)
    assert not refs._unreachable(httpx.ReadTimeout("slow answer"))


def test_work_breaker_skips_claude_work(monkeypatch):
    monkeypatch.setattr(refs, "_work_down_until", 0.0)
    refs._mark_work_down(RuntimeError("down"))
    assert refs._work_down_until > time.monotonic() + 60


def test_run_chunks_respects_budget(monkeypatch):
    monkeypatch.setattr(refs, "_AI_BUDGET_SECONDS", 0.3)
    monkeypatch.setattr(refs, "_chunk_section", lambda s: ["fast", "slow"])

    def chunk(text, use_claude):
        if text == "slow":
            time.sleep(2)
        return [{"title": text}]

    monkeypatch.setattr(refs, "_extract_chunk", chunk)
    t0 = time.monotonic()
    out = refs._run_chunks("x", use_claude=True)
    assert time.monotonic() - t0 < 1.5
    assert [r["title"] for r in out] == ["fast"]


def test_wait_for_orphan_returns_at_once(cache_dirs):
    ana._write_status("w-orphan", "running")
    pre._write_status("w-orphan", "running")
    t0 = time.monotonic()
    assert ana.wait_for_result("w-orphan", timeout=30) is None
    assert pre.wait_for_result("w-orphan", timeout=30) is None
    assert time.monotonic() - t0 < 1
