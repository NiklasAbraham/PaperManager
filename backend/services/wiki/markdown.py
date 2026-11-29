"""Pure helpers for wiki markdown: slugs, citation labels, wikilinks, the index, the log and the
Obsidian vault export. No database, no model calls.

Stored page markdown cites papers as ordinary links ``[Ho et al. 2020](/paper/<id>)`` and links
pages as ``[[slug]]`` or ``[[slug|text]]``. Before a page goes to the model its paper links become
``[P3]`` labels (``Citations.to_labels``) so the model never copies an id, and its reply's labels
become links again (``Citations.to_links``).
"""
from __future__ import annotations

import io
import re
import zipfile

RESERVED = {"index": "index", "overview": "overview", "log": "log"}
KIND_ORDER = {"index": 0, "overview": 1, "concept": 2, "log": 3}

_PAPER_LINK = re.compile(r"\[([^\]\n]+)\]\(/paper/([\w-]+)\)")
_LABEL_GROUP = re.compile(r"\[(P\d+(?:\s*[,;]\s*P\d+)*)\]")
_WIKILINK = re.compile(r"\[\[([^\]\|\n]+)(?:\|([^\]\n]+))?\]\]")


def slugify(text: str, limit: int = 60) -> str:
    """'Classifier-Free Guidance' -> 'classifier-free-guidance'."""
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:limit].rstrip("-") or "page"


def short_cite(meta: dict) -> str:
    """'Ho et al. 2020' from authors and year; the clipped title when there are no authors."""
    authors = [a for a in meta.get("authors") or [] if a]
    year = meta.get("year")
    if authors:
        surname = authors[0].split()[-1]
        text = surname + (" et al." if len(authors) > 2 else f" & {authors[1].split()[-1]}" if len(authors) == 2 else "")
    else:
        title = (meta.get("title") or "Untitled").strip()
        text = title if len(title) <= 40 else title[:39].rstrip() + "…"
    text = text.replace("[", "(").replace("]", ")")
    return f"{text} {year}" if year else text


class Citations:
    """Paper id <-> ``P#`` label registry for one job."""

    def __init__(self) -> None:
        self.label_of: dict[str, str] = {}
        self.id_of: dict[str, str] = {}
        self.text_of: dict[str, str] = {}

    def label(self, paper_id: str, text: str | None = None) -> str:
        if paper_id not in self.label_of:
            lab = f"P{len(self.label_of) + 1}"
            self.label_of[paper_id] = lab
            self.id_of[lab] = paper_id
        if text and paper_id not in self.text_of:
            self.text_of[paper_id] = text
        return self.label_of[paper_id]

    def to_labels(self, markdown: str) -> str:
        """Paper links -> ``[P#]`` labels (registering every paper seen)."""
        return _PAPER_LINK.sub(lambda m: f"[{self.label(m.group(2), m.group(1))}]", markdown or "")

    def to_links(self, markdown: str) -> tuple[str, list[str]]:
        """``[P1]`` / ``[P1, P3]`` -> paper links; unknown labels are dropped. Returns the text and
        the cited ids in first-cited order."""
        cited: list[str] = []

        def repl(m: re.Match) -> str:
            links = []
            for lab in re.findall(r"P\d+", m.group(1)):
                pid = self.id_of.get(lab)
                if not pid:
                    continue
                if pid not in cited:
                    cited.append(pid)
                links.append(f"[{self.text_of.get(pid) or lab}](/paper/{pid})")
            return "; ".join(links)

        text = _LABEL_GROUP.sub(repl, markdown or "")
        text = re.sub(r"[ \t]\(\s*\)", "", text)  # " ([P9])" with an unknown label
        text = re.sub(r"[ \t]+([.,;:])", r"\1", text)
        return text.strip(), cited


def cited_ids(markdown: str) -> list[str]:
    """Paper ids linked in stored markdown, first-cited order."""
    out: list[str] = []
    for m in _PAPER_LINK.finditer(markdown or ""):
        if m.group(2) not in out:
            out.append(m.group(2))
    return out


def wikilinks(markdown: str) -> list[str]:
    """Slugs of the ``[[...]]`` links in the text, first-seen order."""
    out: list[str] = []
    for m in _WIKILINK.finditer(markdown or ""):
        slug = slugify(m.group(1))
        if slug not in out:
            out.append(slug)
    return out


def normalise_wikilinks(markdown: str) -> str:
    """``[[Score Matching]]`` -> ``[[score-matching|Score Matching]]`` so every link uses a slug."""

    def repl(m: re.Match) -> str:
        target, text = m.group(1).strip(), (m.group(2) or "").strip()
        slug = slugify(target)
        shown = text or (target if target != slug else "")
        return f"[[{slug}|{shown}]]" if shown else f"[[{slug}]]"

    return _WIKILINK.sub(repl, markdown or "")


def clean_body(text: str, title: str = "") -> str:
    """Drop a code fence around the reply, a leading H1, and a leading heading of any level that
    repeats the page title (the title is stored and shown separately)."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*\n", "", text)
    text = re.sub(r"\n```\s*$", "", text)
    text = re.sub(r"^#\s+[^\n]*\n+", "", text)
    m = re.match(r"^#{1,6}\s+([^\n]*)\n+", text)
    if m and title and slugify(m.group(1)) == slugify(title):
        text = text[m.end():]
    return text.strip()


def sort_pages(pages: list[dict]) -> list[dict]:
    return sorted(pages, key=lambda p: (KIND_ORDER.get(p.get("kind"), 9), (p.get("title") or "").lower()))


def render_index(project_name: str, pages: list[dict], paper_count: int, updated: str) -> str:
    """The index page, written by code from the page list (never by the model)."""
    lines = [
        f"The wiki of **{project_name}**, compiled by the LLM from {paper_count} paper"
        f"{'s' if paper_count != 1 else ''}. Last updated {updated[:10]}.",
        "",
    ]
    overview = [p for p in pages if p.get("kind") == "overview"]
    concepts = [p for p in sort_pages(pages) if p.get("kind") == "concept"]
    if overview:
        lines += ["## Start here", "", f"- [[overview|{overview[0].get('title') or 'Overview'}]]"
                  + (f": {overview[0]['summary']}" if overview[0].get("summary") else ""), ""]
    if concepts:
        lines += [f"## Concepts ({len(concepts)})", ""]
        for p in concepts:
            line = f"- [[{p['slug']}|{p.get('title') or p['slug']}]]"
            if p.get("summary"):
                line += f": {p['summary']}"
            lines.append(line)
        lines.append("")
    lines += ["## History", "", "- [[log|Log]]: what was added, and when"]
    return "\n".join(lines).strip()


def log_entry(when: str, heading: str, papers: list[dict], pages: list[dict]) -> str:
    """One log entry: heading, the papers that came in, the pages touched (new ones marked)."""
    lines = [f"## {when[:16].replace('T', ' ')} · {heading}", ""]
    for p in papers:
        lines.append(f"- [{p.get('title') or 'Untitled'}](/paper/{p['id']})" + (f" ({p['year']})" if p.get("year") else ""))
    if pages:
        if papers:
            lines.append("")
        lines.append("Pages: " + ", ".join(
            f"[[{p['slug']}|{p.get('title') or p['slug']}]]" + (" (new)" if p.get("new") else "") for p in pages
        ))
    return "\n".join(lines).strip()


def prepend_log(current: str, entry: str, limit: int = 200) -> str:
    """Newest entry first; keep the newest ``limit`` entries."""
    entries = [e.strip() for e in re.split(r"(?m)^(?=## )", current or "") if e.strip().startswith("## ")]
    return "\n\n".join([entry, *entries][:limit])


# --------------------------------------------------------------------------- export

def _vault_path(page: dict) -> str:
    return f"concepts/{page['slug']}.md" if page.get("kind") == "concept" else f"{page['slug']}.md"


def to_vault_markdown(page: dict, frontend_url: str) -> str:
    """A page as an Obsidian note: YAML front matter, H1 title, paper links made absolute."""
    base = (frontend_url or "").rstrip("/")
    body = _PAPER_LINK.sub(lambda m: f"[{m.group(1)}]({base}/paper/{m.group(2)})", page.get("markdown") or "")
    title = (page.get("title") or page["slug"]).replace('"', "'")
    front = [
        "---",
        f'title: "{title}"',
        f"kind: {page.get('kind') or 'concept'}",
        f"updated: {page.get('updated_at') or ''}",
        f"sources: {int(page.get('source_count') or 0)}",
    ]
    if page.get("summary"):
        front.append(f'summary: "{page["summary"].replace(chr(34), chr(39))}"')
    if page.get("human_edited_at"):
        front.append(f"human_edited: {page['human_edited_at']}")
    front.append("---")
    return "\n".join(front) + f"\n\n# {page.get('title') or page['slug']}\n\n{body.strip()}\n"


def vault_zip(project_name: str, pages: list[dict], frontend_url: str) -> bytes:
    """The wiki as a zip with one folder: index.md, overview.md, log.md and concepts/*.md.
    ``[[slug]]`` links resolve in Obsidian by file name."""
    folder = slugify(project_name or "project") + "-wiki"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for page in sort_pages(pages):
            zf.writestr(f"{folder}/{_vault_path(page)}", to_vault_markdown(page, frontend_url))
    return buf.getvalue()
