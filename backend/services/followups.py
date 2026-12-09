"""Highlight follow-ups: questions the user leaves as PDF highlight comments, and the
answers a model writes back into the paper's note (MCP tools `list_followups`,
`answer_followups` in tools/library_tools.py).

Pure text logic, no database. An answer block uses the same separator the frontend's
"save to note" writes (`\\n\\n---\\n**Claude (<date>):**`), so `_split_note` and the note
editor treat it as a saved chat answer, and the user's own text above the first
separator is never touched. Each answered highlight is one section led by an HTML
comment `<!-- followup:<annotation_id> -->` (invisible in the rendered markdown); a
second answer to the same annotation replaces that section in place.
"""
from __future__ import annotations

import re

SEPARATOR = re.compile(r"\n-{3,}\n\*\*Claude \(([^)]*)\):\*\*")
MARKER = re.compile(r"<!-- followup:([^\s>]+) -->")

# Heuristic for "this highlight comment is a request to Claude" (list_followups):
# a question mark, or an imperative / question cue as a whole word or phrase.
# Descriptive tags ("THESIS key sentences", "important") match nothing.
_CUES = (
    "explain", "get", "need", "find", "check", "add", "give me", "please", "what", "why",
    "how", "is it", "did they", "slides", "show me", "tell me", "look up", "summarise",
    "summarize", "compare", "derive", "clarify",
)
_CUE_RE = re.compile(r"\b(?:" + "|".join(re.escape(c) for c in _CUES) + r")\b", re.IGNORECASE)


def is_followup(comment: str | None) -> bool:
    c = (comment or "").strip()
    return bool(c) and ("?" in c or _CUE_RE.search(c) is not None)


def answered_ids(note: str | None) -> set[str]:
    return set(MARKER.findall(note or ""))


def _quote(text: str) -> str:
    return "\n".join("> " + ln if ln.strip() else ">" for ln in text.strip().splitlines())


def _section(item: dict) -> tuple[str | None, str]:
    """(annotation_id or None, markdown section) for one answer item."""
    aid = (item.get("annotation_id") or "").strip() or None
    quote = (item.get("highlighted_text") or "").strip()
    comment = " ".join((item.get("comment") or item.get("question") or "").split())
    page = item.get("page")
    title = comment or " ".join(quote.split()) or "Follow-up"
    title = title if len(title) <= 80 else title[:79] + "…"
    lines = []
    if aid:
        lines.append(f"<!-- followup:{aid} -->")
    lines.append(f"### {title}")
    if quote:
        lines += ["", _quote(quote) + (f"\n> — p. {page}" if page else "")]
    if comment and quote:  # without a quote the heading is the comment itself
        lines += ["", f"*{comment}*"]
    lines += ["", (item.get("answer") or "").strip(), ""]
    return aid, "\n".join(lines)


def _span(note: str, aid: str) -> tuple[int, int] | None:
    """[start, end) of the section marked for `aid`: up to the next marker, the next
    saved-answer separator, or the end of the note."""
    m = re.search(r"<!-- followup:" + re.escape(aid) + r" -->", note)
    if not m:
        return None
    ends = [len(note)]
    nxt = MARKER.search(note, m.end())
    if nxt:
        ends.append(nxt.start())
    sep = SEPARATOR.search(note, m.end())
    if sep:
        ends.append(sep.start())
    return m.start(), min(ends)


def apply_answers(note: str | None, items: list[dict], date: str, session: str = "") -> tuple[str, list[str], list[str]]:
    """New note text plus (answered, replaced) annotation ids. `items` carry `answer`,
    optionally `annotation_id`, `question`, and (filled in by the tool from the paper's
    highlights) `highlighted_text`, `comment`, `page`. Sections for annotations without
    an earlier answer go into ONE new block appended at the end."""
    note = note or ""
    new, answered, replaced = [], [], []
    for item in items:
        aid, sec = _section(item)
        span = _span(note, aid) if aid else None
        if span:
            a, b = span
            tail = note[b:].lstrip("\n")
            note = note[:a] + sec.rstrip("\n") + ("\n\n" + tail if tail else "\n")
            replaced.append(aid)
        else:
            new.append(sec)
        if aid:
            answered.append(aid)
    if new:
        note = (note.rstrip("\n") + f"\n\n---\n**Claude ({date}):** Follow-ups" + (f" ({session})" if session else "") + "\n\n" + "\n".join(new)).lstrip("\n")
    return note, answered, replaced
