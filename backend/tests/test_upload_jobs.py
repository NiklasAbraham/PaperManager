"""Background upload jobs: JobStore and start_upload with a fake ingest (no Neo4j, no network)."""
import json
import threading
import time

import pytest

from services.upload_jobs import JobStore, file_sha256, start_upload


def wait_for(pred, timeout=5):
    t = time.time()
    while time.time() - t < timeout:
        if pred():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "jobs.json")


def gated(gate, result=None, exc=None):
    def ingest(set_stage):
        set_stage("ingest")
        gate.wait(5)
        if exc:
            raise exc
        return result or {"id": "p1", "title": "T", "status": "uploaded", "has_text": True}
    return ingest


def test_returns_fast_and_goes_queued_running_done(store):
    gate = threading.Event()
    t0 = time.time()
    out = start_upload(store, "k1", gated(gate), source="x.pdf", paper_id="p1")
    assert time.time() - t0 < 0.5
    assert out["status"] in ("queued", "running") and out["poll_with"] == "upload_status"
    assert out["paper_id"] == "p1" and out["job_id"]
    jid = out["job_id"]
    assert wait_for(lambda: store.get(jid)["status"] == "running")
    assert store.get(jid)["stage"] == "ingest"
    gate.set()
    assert wait_for(lambda: store.get(jid)["status"] == "done")
    assert store.get(jid)["result"]["has_text"] is True


def test_failure_reported(store):
    gate = threading.Event(); gate.set()
    jid = start_upload(store, "k2", gated(gate, exc=RuntimeError("boom")))["job_id"]
    assert wait_for(lambda: store.get(jid)["status"] == "failed")
    assert "boom" in store.get(jid)["error"]
    # an ingest that reports status=error is a failure too
    out = start_upload(store, "k3", gated(gate, result={"status": "error", "error": "bad pdf"}))
    assert wait_for(lambda: store.get(out["job_id"])["status"] == "failed")
    assert store.get(out["job_id"])["error"] == "bad pdf"
    # failed jobs do not block a retry
    again = start_upload(store, "k2", gated(gate))
    assert not again.get("duplicate") and again["job_id"] != jid


def test_duplicate_guard_running_and_done(store, tmp_path):
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4 same")
    g = tmp_path / "b.pdf"; g.write_bytes(b"%PDF-1.4 same")
    key = f"sha256:{file_sha256(str(f))}"
    assert key == f"sha256:{file_sha256(str(g))}"
    gate = threading.Event()
    first = start_upload(store, key, gated(gate))
    second = start_upload(store, key, gated(gate))
    assert second["duplicate"] and second["job_id"] == first["job_id"]
    gate.set()
    assert wait_for(lambda: store.get(first["job_id"])["status"] == "done")
    third = start_upload(store, key, gated(gate))
    assert third["duplicate"] and third["job_id"] == first["job_id"] and third["status"] == "done"
    assert len(store.jobs) == 1


def test_interrupted_job_reads_failed_after_reload(tmp_path):
    path = tmp_path / "jobs.json"
    s1 = JobStore(path)
    gate = threading.Event()
    jid = start_upload(s1, "k", gated(gate))["job_id"]
    assert wait_for(lambda: s1.get(jid)["status"] == "running")
    s2 = JobStore(path, pid_alive_fn=lambda pid: False)  # "restart": the owner is gone
    j = s2.get(jid)
    assert j["status"] == "failed" and j["error"] == "interrupted"
    assert json.loads(path.read_text())["jobs"][0]["status"] == "failed"
    gate.set()


def test_history_capped(tmp_path):
    s = JobStore(tmp_path / "j.json", max_jobs=5)
    gate = threading.Event(); gate.set()
    for i in range(9):
        jid = start_upload(s, f"k{i}", gated(gate))["job_id"]
        wait_for(lambda: s.get(jid)["status"] == "done")
    assert len(s.recent(100)) == 5
    assert len(json.loads((tmp_path / "j.json").read_text())["jobs"]) == 5


def test_wait_true_blocks_and_returns_old_fields(store):
    gate = threading.Event(); gate.set()
    out = start_upload(store, "kw", gated(gate), wait=True)
    assert out["status"] == "done" and out["id"] == "p1" and out["paper_id"] == "p1"
    assert out["ingest_status"] == "uploaded" and out["job_id"]
