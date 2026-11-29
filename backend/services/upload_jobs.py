"""Background upload jobs for the MCP `upload_pdf` / `upload_status` tools.

An ingest (docling text, summary, claims, figures) takes minutes; an MCP call must not.
`JobStore.submit` registers a job, runs the slow function on a thread pool and returns
the job record at once. Jobs live in memory and in a small JSON file, so another MCP
process (one per client, `docker exec`) and a restart see them. A job recorded as
queued/running whose owner process is gone reads as `failed: interrupted` on load.
History is capped (`MAX_JOBS`).

No Neo4j or network here: the ingest is a callable `fn(set_stage) -> dict`.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

MAX_JOBS = 500
ACTIVE = ("queued", "running")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def default_path() -> Path:
    configured = os.environ.get("UPLOAD_JOBS_PATH", "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent.parent / "data" / "upload_jobs.json"


class JobStore:
    def __init__(self, path: Path | str | None = None, max_workers: int = 2,
                 pid_alive_fn: Callable[[int], bool] = pid_alive, max_jobs: int = MAX_JOBS):
        self.path = Path(path) if path else default_path()
        self.max_jobs = max_jobs
        self._alive = pid_alive_fn
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="upload-job")
        self.jobs: dict[str, dict] = {}
        self._futures: dict = {}
        self._load()

    # ── persistence ───────────────────────────────────────────────────────────
    def _read_file(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text())
            return {j["job_id"]: j for j in data.get("jobs", [])}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _write(self) -> None:
        """Merge with the file (other processes write it too), cap, write atomically."""
        with self._lock:
            merged = self._read_file() | self.jobs
            rows = sorted(merged.values(), key=lambda j: j["created"])[-self.max_jobs:]
            self.jobs = {j["job_id"]: j for j in rows}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps({"jobs": rows}))
                os.replace(tmp, self.path)
            except OSError:
                pass  # memory still works

    def _load(self) -> None:
        with self._lock:
            self.jobs = self._read_file()
            if self._fail_orphans():
                self._write()

    def _fail_orphans(self) -> bool:
        changed = False
        for jid, j in self.jobs.items():
            if j["status"] not in ACTIVE or jid in self._futures:
                continue  # finished, or running in this process
            owner = j.get("owner_pid", -1)
            if owner == os.getpid() or not self._alive(owner):
                j.update(status="failed", error="interrupted", stage="interrupted", finished=time.time())
                changed = True
        return changed

    def refresh(self) -> None:
        """Pick up other processes' progress; fail jobs whose owner died."""
        with self._lock:
            disk = self._read_file()
            for jid, j in disk.items():
                mine = self.jobs.get(jid)
                if mine is None or (j["status"] not in ACTIVE and mine["status"] in ACTIVE and jid not in self._futures):
                    self.jobs[jid] = j
            if self._fail_orphans():
                self._write()

    # ── API ───────────────────────────────────────────────────────────────────
    def find_duplicate(self, key: str) -> dict | None:
        """Newest job with this key that is active or done."""
        self.refresh()
        with self._lock:
            hits = [j for j in self.jobs.values() if j.get("key") == key and j["status"] in ACTIVE + ("done",)]
            return max(hits, key=lambda j: j["created"]) if hits else None

    def submit(self, key: str, fn: Callable[[Callable[[str], None]], dict],
               meta: dict | None = None) -> tuple[dict, bool]:
        """Register and start a job. Returns (job, duplicate). A duplicate is the existing job."""
        with self._lock:
            dup = self.find_duplicate(key)
            if dup:
                return dict(dup), True
            jid = uuid.uuid4().hex[:12]
            job = {"job_id": jid, "key": key, "status": "queued", "stage": "queued",
                   "created": time.time(), "started": None, "finished": None,
                   "owner_pid": os.getpid(), "paper_id": None, "result": None, "error": None,
                   **(meta or {})}
            self.jobs[jid] = job
            self._write()
            self._futures[jid] = self._pool.submit(self._run, jid, fn)
            return dict(job), False

    def _set(self, jid: str, **kw) -> None:
        with self._lock:
            self.jobs[jid].update(kw)
            self._write()

    def _run(self, jid: str, fn) -> None:
        self._set(jid, status="running", stage="running", started=time.time())
        try:
            res = fn(lambda stage: self._set(jid, stage=stage)) or {}
            failed = res.get("status") in ("error", "no-pdf")
            self._set(jid, status="failed" if failed else "done", stage="failed" if failed else "done",
                      finished=time.time(), result=res, paper_id=res.get("id") or res.get("paper_id"),
                      error=(res.get("error") or res.get("status")) if failed else None)
        except Exception as e:  # noqa: BLE001
            self._set(jid, status="failed", stage="failed", finished=time.time(), error=repr(e)[:500])

    def set_paper_id(self, jid: str, paper_id: str | None) -> None:
        if paper_id:
            self._set(jid, paper_id=paper_id)

    def get(self, jid: str) -> dict | None:
        self.refresh()
        with self._lock:
            j = self.jobs.get(jid)
            return dict(j) if j else None

    def recent(self, n: int) -> list[dict]:
        self.refresh()
        with self._lock:
            rows = sorted(self.jobs.values(), key=lambda j: j["created"], reverse=True)[:n]
            return [dict(j) for j in rows]

    def wait(self, jid: str, timeout: float | None = None) -> dict | None:
        fut = self._futures.get(jid)
        if fut:
            try:
                fut.result(timeout)
            except Exception:  # noqa: BLE001
                pass
        return self.get(jid)


def view(job: dict, url_base: str = "", now: float | None = None) -> dict:
    """Client-facing row of a job record."""
    now = now or time.time()
    end = job.get("finished") or now
    res = job.get("result") or {}
    pid = job.get("paper_id")
    out = {"job_id": job["job_id"], "status": job["status"], "stage": job.get("stage"),
           "paper_id": pid, "url": f"{url_base.rstrip('/')}/paper/{pid}" if pid and url_base else None,
           "has_text": res.get("has_text"), "error": job.get("error"),
           "elapsed_s": round(end - job["created"], 1), "source": job.get("source"),
           "title": res.get("title")}
    if res.get("status"):
        out["ingest_status"] = res["status"]
    return out


_store: JobStore | None = None


def get_store() -> JobStore:
    global _store
    if _store is None:
        _store = JobStore()
    return _store


def file_sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def start_upload(store: JobStore, key: str, ingest: Callable[[Callable[[str], None]], dict], *,
                 source: str = "", paper_id: str | None = None, wait: bool = False,
                 url_base: str = "") -> dict:
    """Start (or find) the job for `key`. Returns at once unless `wait`; then the ingest result
    (the old synchronous return value) is merged into the answer."""
    job, duplicate = store.submit(key, ingest, {"source": source, "paper_id": paper_id})
    if wait and not duplicate:
        job = store.wait(job["job_id"]) or job
    out = view(job, url_base)
    out["poll_with"] = "upload_status"
    if duplicate:
        out["duplicate"] = True
    if wait and not duplicate:
        res = dict(job.get("result") or {})
        res.pop("at", None)
        out = {**res, **{k: v for k, v in out.items() if v is not None}}
        out["paper_id"] = out.get("paper_id") or res.get("id")
    return out
