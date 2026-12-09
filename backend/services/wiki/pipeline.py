"""The wiki pipeline: compile a project's papers and filed answers into its wiki pages.

``run_wiki(project_id)`` runs in a job thread (``jobs.py``) and works until nothing is left:
first the inbox (chat answers and reports filed in with "Save to wiki"), then the project's
papers that are not compiled yet, in batches of ``BATCH_SIZE``. For each batch or inbox item:

1. plan   one JSON call: which concept pages to update or create, with which sources
2. pages  one call per page: the complete updated page, citing sources as ``[P3]`` labels
          (the overview is updated with every paper batch)
3. log    an entry is prepended to the log page (written by code)

At the end the index page is rewritten from the page list (by code) and the links between
pages are recomputed. A page someone edited by hand keeps that mark, and the model is told to
keep their text. Failures become ``status = failed`` with a short error.
"""
from __future__ import annotations

import contextlib
import logging
import re
from datetime import datetime, timedelta, timezone

from db.queries import wiki as q
from services.auth import reset_request_user, set_request_user
from services.reports import llm, retrieval
from services.reports.pipeline import load_prompt
from services.wiki import markdown as wm

log = logging.getLogger(__name__)

try:  # the token ledger is optional (services/usage)
    from services.usage import usage_context
except ImportError:  # pragma: no cover

    def usage_context(**_kwargs):
        return contextlib.nullcontext()


BATCH_SIZE = 6
MAX_CONCEPT_PAGES = 6
SOURCE_CHARS = 3500
FILE_CHARS = 9000
SUMMARY_GRACE = timedelta(minutes=30)
WORDS = {"overview": 700, "concept": 450}
MAX_TOKENS = {"overview": 3200, "concept": 2400}
GUIDES = {
    "overview": (
        "This is the overview, the entry page of the wiki: what the project is about, the main lines "
        "of work, how the key concepts relate (link their pages), the central results, where the "
        "papers disagree and which questions are open."
    ),
    "concept": (
        "This is a concept page: what the concept is, how it works, its variants, what the project's "
        "papers do with it and find, its limits, and how it relates to the other concepts."
    ),
}
FILED_LABEL = "A"


class WikiError(Exception):
    """A failure with a message fit to show the user."""


class _Stop(Exception):
    """The job was cancelled or the wiki deleted."""


def _clip(text: str | None, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalise_plan(data: dict, existing: dict[str, dict], valid_labels: set[str], limit: int) -> list[dict]:
    """The model's page list, cleaned: known labels only, reserved slugs dropped, at most ``limit``.

    An existing slug (or a title whose slug exists) updates that page; anything else is new.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for raw in data.get("pages") or []:
        if len(out) == limit:
            break
        if not isinstance(raw, dict):
            continue
        title = _clip(str(raw.get("title") or ""), 120)
        given = wm.slugify(str(raw.get("slug") or "")) if str(raw.get("slug") or "").strip() else ""
        slug = given if given in existing else wm.slugify(title) if title else ""
        if not slug or slug in wm.RESERVED or slug in seen:
            continue
        if slug in existing and existing[slug].get("kind") != "concept":
            continue
        labels = []
        for lab in raw.get("sources") or []:
            lab = str(lab).strip().upper().strip("[]")
            if lab in valid_labels and lab not in labels:
                labels.append(lab)
        if not labels:
            continue
        seen.add(slug)
        out.append({
            "slug": slug,
            "title": title or (existing.get(slug) or {}).get("title") or slug,
            "summary": _clip(str(raw.get("summary") or ""), 240),
            "labels": labels,
            "new": slug not in existing,
        })
    return out


class _Job:
    def __init__(self, driver, project_id: str, project_name: str, model: str, cancel_event=None) -> None:
        self.driver = driver
        self.project_id = project_id
        self.project_name = project_name or "this project"
        self.model = model if model in llm.MODELS else llm.DEFAULT_MODEL
        self.cancel_event = cancel_event
        self.pages: dict[str, dict] = {p["slug"]: p for p in q.pages_with_markdown(driver, project_id)}
        self.done = 0
        self.total = 1

    # -- plumbing

    def step(self, stage: str, message: str) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise _Stop()
        if q.get_wiki(self.driver, self.project_id) is None:
            raise _Stop()
        progress = min(99, round(100 * self.done / max(1, self.total)))
        q.set_state(self.driver, self.project_id, status="running", stage=stage, progress=progress, message=message)

    def ask(self, prompt: str, max_tokens: int, json_mode: bool = False) -> str:
        return llm.complete(
            [{"role": "user", "content": prompt}], model=self.model, max_tokens=max_tokens, json_mode=json_mode
        )

    def _page_list(self) -> str:
        rows = [p for p in wm.sort_pages(list(self.pages.values())) if p.get("kind") in ("overview", "concept")]
        return "\n".join(f"{p['slug']} | {p.get('title')} | {p.get('summary') or ''}" for p in rows) or "(no pages yet)"

    def _vocabulary(self) -> str:
        try:
            from db.queries.concept_map import project_vocabulary

            names = project_vocabulary(self.driver, self.project_id, 60)
        except Exception as exc:  # noqa: BLE001 — the concept map is optional here
            log.warning("wiki %s: no concept map vocabulary: %s", self.project_id, exc)
            names = []
        return ", ".join(names) or "(none)"

    # -- stages

    def run(self, rebuild: bool, manual: bool) -> None:
        if rebuild:
            self.step("rebuild", "Clearing the pages for a rebuild")
            q.reset_for_rebuild(self.driver, self.project_id)
            self.pages = {p["slug"]: p for p in q.pages_with_markdown(self.driver, self.project_id)}
        ready_before = None if manual else (datetime.now(timezone.utc) - SUMMARY_GRACE).isoformat()
        wiki = q.get_wiki(self.driver, self.project_id) or {}
        pending = q.pending_papers(self.driver, self.project_id, ready_before)
        self.total = max(1, len(pending) + int(wiki.get("inbox") or 0))
        while True:
            item = q.next_inbox(self.driver, self.project_id)
            if item:
                self.file_in(item)
                q.delete_inbox(self.driver, item["id"])
                self.done += 1
                continue
            pending = q.pending_papers(self.driver, self.project_id, ready_before)
            if not pending:
                break
            self.total = max(self.total, self.done + len(pending))
            batch = pending[:BATCH_SIZE]
            self.ingest(batch)
            q.mark_ingested(self.driver, self.project_id, batch)
            self.done += len(batch)
        self.finish()

    def ingest(self, ids: list[str]) -> None:
        evidence = retrieval.fetch_evidence(self.driver, ids)
        papers = [evidence[i] for i in ids if i in evidence]
        if not papers:
            return
        self.step("plan", f"Reading {len(papers)} new paper{'s' if len(papers) != 1 else ''}")
        cites = wm.Citations()
        lines, blocks = [], {}
        for p in papers:
            lab = cites.label(p["id"], wm.short_cite(p))
            year = f" ({p['year']})" if p.get("year") else ""
            lines.append(f"[{lab}] {_clip(p.get('title'), 160)}{year}: {_clip(p.get('summary') or p.get('abstract'), 500)}")
            blocks[lab] = retrieval.format_source(lab, p, [], SOURCE_CHARS)
        planned = self.plan("Papers added to the project:\n" + "\n".join(lines), set(blocks))
        overview = self.pages.get("overview")
        planned.append({
            "slug": "overview",
            "kind": "overview",
            "title": (overview or {}).get("title") or f"{self.project_name}: overview",
            "summary": (overview or {}).get("summary") or f"What the papers of {self.project_name} establish, and how.",
            "labels": list(blocks),
            "new": overview is None,
        })
        touched = []
        for i, page in enumerate(planned):
            self.step("pages", f"Writing page {i + 1} of {len(planned)}: {page['title']}")
            sources = "\n\n".join(blocks[lab] for lab in page["labels"])
            if self.write_page(page, sources, cites, [p for p in planned if p is not page]):
                touched.append(page)
        self.add_log(f"Added {len(papers)} paper{'s' if len(papers) != 1 else ''}", papers, touched)

    def file_in(self, item: dict) -> None:
        title = _clip(item.get("title"), 120) or "Saved answer"
        origin = "report" if item.get("origin") == "report" else "chat answer"
        self.step("plan", f"Filing in the {origin} “{title}”")
        cites = wm.Citations()
        text = cites.to_labels(item.get("markdown") or "")
        text = text if len(text) <= FILE_CHARS else text[: FILE_CHARS - 1] + "…"
        block = f"[{FILED_LABEL}] A {origin} saved to the wiki, “{title}”. Its [P#] labels cite papers.\n{text}"
        valid = set(cites.id_of) | {FILED_LABEL}
        planned = self.plan(f"A {origin} the user saved to the wiki:\n{block}", valid)
        if not planned:
            slug = wm.slugify(title)
            if slug in wm.RESERVED or (slug in self.pages and self.pages[slug].get("kind") != "concept"):
                slug = f"{slug}-notes"
            planned = [{"slug": slug, "title": title, "summary": _clip(text, 200), "labels": [FILED_LABEL],
                        "new": slug not in self.pages}]
        touched = []
        for i, page in enumerate(planned):
            self.step("pages", f"Writing page {i + 1} of {len(planned)}: {page['title']}")
            if self.write_page(page, block, cites, [p for p in planned if p is not page]):
                touched.append(page)
        self.add_log(f"Filed in a {origin}: {title}", [], touched)

    def plan(self, new_text: str, valid_labels: set[str]) -> list[dict]:
        prompt = load_prompt(
            "wiki_plan.txt",
            PROJECT=self.project_name,
            NEW=new_text,
            PAGES=self._page_list(),
            VOCABULARY=self._vocabulary(),
            MAX_PAGES=str(MAX_CONCEPT_PAGES),
        )
        for attempt in range(2):
            try:
                data = llm.parse_json(self.ask(prompt, 1800, json_mode=True))
                return normalise_plan(data, self.pages, valid_labels, MAX_CONCEPT_PAGES)
            except ValueError as exc:
                log.warning("wiki %s: plan attempt %d invalid: %s", self.project_id, attempt + 1, exc)
        return []

    def write_page(self, page: dict, sources: str, cites: wm.Citations, siblings: list[dict]) -> bool:
        kind = page.get("kind") or "concept"
        existing = self.pages.get(page["slug"])
        current = cites.to_labels((existing or {}).get("markdown") or "")
        already = [cites.label_of[pid] for pid in wm.cited_ids((existing or {}).get("markdown") or "")]
        cited_lines = "\n".join(
            f"[{lab}] {cites.text_of.get(cites.id_of[lab], lab)}" for lab in already
        ) or "(none)"
        human = ""
        if existing and existing.get("human_edited_at"):
            human = (
                f"\nA person edited this page by hand (last on {str(existing['human_edited_at'])[:10]}). "
                "Keep their wording, claims and structure; add the new material around it and do not "
                "remove or reword anything they wrote.\n"
            )
        others = [p for p in self.pages.values() if p["slug"] != page["slug"] and p.get("kind") in ("overview", "concept")]
        others += [p for p in siblings if p["slug"] not in self.pages and p["slug"] != page["slug"]]
        links = "\n".join(f"- [[{p['slug']}]]: {p.get('title')}" for p in others) or "(none yet)"
        prompt = load_prompt(
            "wiki_page.txt",
            PROJECT=self.project_name,
            TITLE=page["title"],
            KIND="the overview page" if kind == "overview" else "a concept page",
            SUMMARY=page.get("summary") or page["title"],
            GUIDE=GUIDES[kind],
            CURRENT=current or "",
            HUMAN=human,
            CITED=cited_lines,
            SOURCES=sources,
            LINKS=links,
            WORDS=str(WORDS[kind]),
        )
        body = ""
        for _ in range(2):
            body = wm.clean_body(self.ask(prompt, MAX_TOKENS[kind]), page["title"])
            if body:
                break
        if not body:
            log.warning("wiki %s: the model returned nothing for page %s", self.project_id, page["slug"])
            return False
        body = re.sub(r"\s?\[" + FILED_LABEL + r"\]", "", wm.normalise_wikilinks(body))
        md, cited = cites.to_links(body)
        record = {
            "slug": page["slug"],
            "kind": kind,
            "title": page["title"],
            "summary": page.get("summary") or (existing or {}).get("summary") or "",
            "markdown": md,
        }
        q.save_page(self.driver, self.project_id, record, cited_ids=cited, link_slugs=wm.wikilinks(md))
        self.pages[page["slug"]] = {**(existing or {}), **record, "source_count": len(cited)}
        return True

    def add_log(self, heading: str, papers: list[dict], touched: list[dict]) -> None:
        entry = wm.log_entry(_now(), heading, papers, touched)
        current = (self.pages.get("log") or {}).get("markdown") or ""
        md = wm.prepend_log(current, entry)
        record = {"slug": "log", "kind": "log", "title": "Log", "summary": "What was added to the wiki, newest first.",
                  "markdown": md}
        q.save_page(self.driver, self.project_id, record, cited_ids=[], link_slugs=wm.wikilinks(md))
        self.pages["log"] = {**(self.pages.get("log") or {}), **record}

    def finish(self) -> None:
        wiki = q.get_wiki(self.driver, self.project_id) or {}
        md = wm.render_index(self.project_name, list(self.pages.values()), int(wiki.get("ingested") or 0), _now())
        record = {"slug": "index", "kind": "index", "title": "Index",
                  "summary": "Every page of the wiki with a one-line summary.", "markdown": md}
        q.save_page(self.driver, self.project_id, record, cited_ids=[], link_slugs=wm.wikilinks(md))
        self.pages["index"] = record
        q.relink_all(self.driver, self.project_id, {s: wm.wikilinks(p.get("markdown") or "") for s, p in self.pages.items()})


def _error_text(exc: Exception) -> str:
    if isinstance(exc, WikiError):
        return str(exc)[:1000]
    return f"{type(exc).__name__}: {exc}"[:1000]


def run_wiki(project_id: str, *, rebuild: bool = False, manual: bool = True, cancel_event=None, driver=None) -> None:
    """Bring the project's wiki up to date (or rebuild it); never raises."""
    token = None
    try:
        if driver is None:
            from db.connection import get_driver

            driver = get_driver()
        wiki = q.get_wiki(driver, project_id)
        if not wiki:
            return
        from db.queries.projects import get_project

        project = get_project(driver, project_id) or {}
        owner = wiki.get("owner") or ""
        token = set_request_user(owner)
        q.set_state(driver, project_id, status="running", stage="starting", progress=0, error="",
                    message="Starting", started_at=_now())
        with usage_context(feature="wiki", user=owner):
            _Job(driver, project_id, project.get("name") or "", wiki.get("model") or "", cancel_event).run(rebuild, manual)
        q.set_state(driver, project_id, status="done", stage="done", progress=100, message="Up to date",
                    finished_at=_now())
    except _Stop:
        log.info("wiki %s: stopped", project_id)
        with contextlib.suppress(Exception):
            q.set_state(driver, project_id, status="cancelled", stage="cancelled", message="Stopped")
    except Exception as exc:  # noqa: BLE001 — a job must never crash its thread
        log.exception("wiki %s failed", project_id)
        with contextlib.suppress(Exception):
            q.set_state(driver, project_id, status="failed", stage="failed", error=_error_text(exc))
    finally:
        if token is not None:
            reset_request_user(token)
