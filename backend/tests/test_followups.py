"""Highlight follow-ups: services/followups.py (pure) and the MCP tools list_followups /
answer_followups in tools/library_tools.py, run against a small scripted fake driver."""
import json

import pytest

from services import followups as fu
from tools import library_tools as lt

DATE = "2026-11-19"
A1 = {"annotation_id": "a1", "answer": "Walk-jump: $y=x+\\sigma\\epsilon$.", "highlighted_text": "denoise the walk",
      "comment": "explain walk-jump to me", "page": 3}
A2 = {"annotation_id": "a2", "answer": "No, one sigma.", "highlighted_text": "sigma fixed", "comment": "did they try other sigma?", "page": 5}


def test_append_to_empty_note():
    note, ans, rep = fu.apply_answers("", [A1], DATE)
    assert note.startswith("---\n**Claude (2026-11-19):** Follow-ups")
    assert "<!-- followup:a1 -->\n### explain walk-jump to me" in note
    assert "> denoise the walk\n> — p. 3" in note and "*explain walk-jump to me*" in note
    assert "$y=x+\\sigma\\epsilon$" in note
    assert (ans, rep) == (["a1"], [])


def test_append_below_own_text_keeps_it_and_is_split_note_compatible():
    own = "My thoughts.\n\n- point"
    note, _, _ = fu.apply_answers(own, [A1, A2], DATE, "chat 7")
    assert note.startswith(own + "\n\n---\n**Claude (2026-11-19):** Follow-ups (chat 7)")
    assert note.count("**Claude (") == 1 and note.count("### ") == 2
    sp = lt._split_note(note, full=False)
    assert sp["own_text"] == own and sp["saved_answers"] == 1


def test_second_answer_replaces_in_place():
    own = "Mine."
    n1, _, _ = fu.apply_answers(own, [A1, A2], DATE)
    n2, ans, rep = fu.apply_answers(n1, [{**A1, "answer": "NEW ANSWER"}], "2026-11-20")
    assert (ans, rep) == (["a1"], ["a1"])
    assert "NEW ANSWER" in n2 and "$y=x+" not in n2
    assert n2.count("followup:a1") == 1 and "No, one sigma." in n2   # a2 untouched
    assert n2.count("**Claude (") == 1 and n2.startswith(own + "\n\n---")
    assert n2.index("followup:a1") < n2.index("followup:a2")
    n3, _, rep = fu.apply_answers(n2, [{**A2, "answer": "A2 new"}], DATE)   # last section
    assert rep == ["a2"] and "A2 new" in n3 and "No, one sigma." not in n3 and "NEW ANSWER" in n3


def test_replace_does_not_eat_a_later_saved_answer():
    n1, _, _ = fu.apply_answers("Mine.", [A1], DATE)
    n1 += "\n\n---\n**Claude (1.1.2026):**\n\nchat answer"
    n2, _, rep = fu.apply_answers(n1, [{**A1, "answer": "X"}], DATE)
    assert rep == ["a1"] and "chat answer" in n2 and "$y=x+" not in n2
    assert n2.count("**Claude (") == 2


def test_question_without_annotation_appends_without_marker():
    note, ans, _ = fu.apply_answers("", [{"question": "What is sigma?", "answer": "noise level"}], DATE)
    assert "### What is sigma?" in note and "followup:" not in note and ans == []


@pytest.mark.parametrize("c,yes", [
    ("explain walk-jump to me", True), ("did they try other sigma?", True), ("get me this paper", True),
    ("need the code", True), ("slides", True), ("Please check eq 4", True), ("how is x chosen", True),
    ("THESIS key sentences", False), ("important", False), ("", False), (None, False),
    ("budget table", False), ("target", False),   # cues match whole words only
])
def test_is_followup(c, yes):
    assert fu.is_followup(c) is yes


# ── tools, with a scripted fake driver ───────────────────────────────────────

class _Rec(dict):
    pass


class FakeDriver:
    def __init__(self, anns, note=None):
        self.anns, self.note = anns, note

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, q, **kw):
        outer = self

        class R:
            def single(s):
                return _Rec(title="T", anns=outer.anns)

            def __iter__(s):
                return iter([_Rec(id="p1", title="T", a=a, note=outer.note) for a in outer.anns])
        return R()


@pytest.fixture
def tools(monkeypatch):
    class M:
        def __init__(self):
            self.f = {}

        def tool(self, **kw):
            return lambda fn: self.f.setdefault(fn.__name__.lstrip("_"), fn) or fn
    m = M()
    lt.register(m)
    return m.f


ANNS = [
    {"id": "a1", "page_number": 3, "highlighted_text": "denoise the walk", "note": "explain walk-jump to me", "created_at": "2"},
    {"id": "a2", "page_number": 5, "highlighted_text": "sigma fixed", "note": "did they try other sigma?", "created_at": "1"},
    {"id": "a3", "page_number": 6, "highlighted_text": "key", "note": "THESIS key sentences", "created_at": "0"},
]


def test_list_followups_heuristic_and_answered_flag(tools, monkeypatch):
    note = "Mine\n\n---\n**Claude (2026-11-19):** Follow-ups\n\n<!-- followup:a1 -->\n### x\n\nans\n"
    monkeypatch.setattr(lt, "get_driver", lambda: FakeDriver(ANNS, note))
    allf = json.loads(tools["list_followups"](unanswered_only=False))["followups"]
    assert {f["annotation_id"]: f["answered"] for f in allf} == {"a1": True, "a2": False}   # a3 is a tag
    open_ = json.loads(tools["list_followups"]())
    assert [f["annotation_id"] for f in open_["followups"]] == ["a2"]


def test_answer_followups_end_to_end(tools, monkeypatch):
    store = {"content": "Own text."}
    monkeypatch.setattr(lt, "get_driver", lambda: FakeDriver(ANNS))
    import db.queries.notes as nq
    monkeypatch.setattr(nq, "get_paper_note", lambda d, pid: {"content": store["content"]})
    monkeypatch.setattr(nq, "upsert_note", lambda d, pid, c: store.update(content=c) or {"id": "n1"})
    monkeypatch.setattr(nq, "set_mentions", lambda *a: None)
    r = json.loads(tools["answer_followups"]("p1", [{"annotation_id": "a1", "answer": "first"},
                                                    {"annotation_id": "zz", "answer": "orphan"}]))
    assert r["answered"] == ["a1"] and r["replaced"] == [] and r["unknown_annotations"] == ["zz"]
    assert store["content"].startswith("Own text.\n\n---\n**Claude (") and "> denoise the walk" in store["content"]
    r = json.loads(tools["answer_followups"]("p1", [{"annotation_id": "a1", "answer": "second"}]))
    assert r["replaced"] == ["a1"] and "second" in store["content"] and "first" not in store["content"]
    assert store["content"].startswith("Own text.\n\n---")
    assert "error" in json.loads(tools["answer_followups"]("p1", []))
