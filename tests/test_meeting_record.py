"""After a meeting the main agent finds it by how the user speaks of it, and reads all of it."""
import json

from novakit.assistant.meeting import record, session
from tests.meeting_fakes import Client, held, make, prompt


def fits(*ids, clear=True):
    return json.dumps({"fits": list(ids), "clear": clear})


def test_days_later_the_right_meeting_is_found_and_read(tmp_path):
    x = make(tmp_path, Client([fits(2)]))
    held(x, "Budget", ["Too dear"], day=8, summary_line="Alex pays")
    held(x, "Website launch", ["We launch on Thursday"], day=6, people=["Maya"], summary_line="Thursday the 14th")
    held(x, "Website launch", ["Hello"], day=1)
    said = session.run_tool(x.ms, {"action": "find", "text": "the launch call with Maya last week"})
    assert said.startswith("It is this one.") and "2 | " in said and "Alex pays" not in said
    asked = prompt(x.client.calls[0])
    assert "THEY SAY: the launch call with Maya last week" in asked and "TODAY: " in asked and "Alex pays" in asked
    said = session.run_tool(x.ms, {"action": "read", "meeting": 2})
    assert said.startswith("MEETING 2, part 1 of 1.") and "We launch on Thursday" in said and "untrusted" in said


def test_two_that_fit_are_asked_about_not_guessed(tmp_path):
    x = make(tmp_path, Client([fits(2, 1, clear=False)]))
    held(x, "Website launch", ["a"], day=3, people=["Maya"]), held(x, "Website launch", ["b"], day=2, people=["Maya"])
    said = session.run_tool(x.ms, {"action": "find", "text": "the launch call"})
    assert said.startswith("2 meetings fit") and "which of them do they mean?" in said and "do not take the newest" in said
    assert "1 | " in said and "2 | " in said


def test_none_and_the_newest(tmp_path):
    x = make(tmp_path, Client([fits(99, clear=False)]))
    assert session.run_tool(x.ms, {"action": "find", "text": ""}).startswith("No meeting fits")
    held(x, "A", ["a"], day=2), held(x, "B", ["b"], day=1)
    assert session.run_tool(x.ms, {"action": "find", "text": "the boat"}).startswith("No meeting fits")
    said = session.run_tool(x.ms, {"action": "find"})
    assert said.index("| B |") < said.index("| A |") and len(x.client.calls) == 1
    assert "no meeting 9" in session.run_tool(x.ms, {"action": "read", "meeting": 9})


def test_a_transcript_longer_than_one_read_comes_whole_in_parts(tmp_path):
    x = make(tmp_path, pages=True)
    mid = held(x, "Long one", [f"remark number {i} about the delivery plan and what it needs" for i in range(1, 1501)])
    got, part, count = "", 1, 1
    while part <= count:
        said = session.run_tool(x.ms, {"action": "read", "meeting": mid, "part": part})
        head, body = said.split("\n", 1)
        count = int(head.split(" of ")[1].split(".")[0])
        assert (f"Read part {part + 1} too" in head) == (part < count)
        got += body
        part += 1
    assert count > 3 and all(f"remark number {i} about" in got for i in range(1, 1501))
    whole = record.text(x.store, mid)
    assert "".join(record.parts(whole)) == whole and all(len(p) <= record.PART for p in record.parts(whole))
    assert "".join(record.parts("x" * 60_000)) == "x" * 60_000                       # one line longer than a part
    assert "has" in session.run_tool(x.ms, {"action": "read", "meeting": mid, "part": count + 1})


def test_the_record_has_everything(tmp_path):
    x = make(tmp_path, pages=True)
    last = held(x, "Website launch", ["a"], day=8, series_key="weekly", summary_line="Bank first")
    mid = held(x, "Website launch", ["We launch on Thursday"], series_key="weekly", people=["Maya"], about="Our biggest one")
    s = x.store
    s.save_speaker(mid, 1, "Maya", False, "talk", "")
    s.save_card(mid, {"id": 1, "kind": "say", "origin": "press", "question": "How long?", "text": "Three days.", "status": "done",
                      "run": 1, "sources": [], "lines": [], "t": 5, "pinned": False})
    s.add_mark(mid, 8, "Ask the bank")
    s.save_brief("k", meeting_id=mid, starts=1.0, t=1.0, state="ready", event={}, body={
        "about": {"text": "The date", "sources": [1]}, "open": [{"text": "Maya owes a list", "sources": [1]}],
        "sources": [{"n": 1, "title": "Old mail", "label": "Mail"}], "missing": []})
    whole = record.text(s, mid)
    for part in ("Ask the bank", "Maya (a guess)", f"{last} | ", "Bank first", "Maya owes a list (Old mail)", "Three days.", "We launch on Thursday",
                 "Our biggest one"):
        assert part in whole, part
    n = s.add_notes(mid, {"summary": "All good", "summary_line": "Thursday", "topics": [], "decisions": [
        {"text": "Launch on Thursday", "lines": [1], "quote": "We launch on Thursday"}], "questions": [], "still_open": [], "my_notes": []})
    s.set_actions(mid, n["id"], [{"text": "Write the mail", "owner": "Sam", "mine": True, "due": "2026-12-24"}])
    x.client.answers = [json.dumps({"people": [], "projects": []})]
    x.ms.pages.write(mid)
    x.ms.pages.wiki.save("people/maya.md", f"# Maya\n- leads ([Launch](../{x.ms.pages.wiki.rel(s.get(mid)['page'])}))", "")
    said = session.run_tool(x.ms, {"action": "read", "meeting": mid})
    for part in ("Launch on Thursday", "Write the mail [Sam, by 2026-12-24]", "people/maya.md", f"/raw/{mid}.md"):
        assert part in said, part


def test_a_transcript_that_is_gone_says_so(tmp_path):
    x = make(tmp_path)
    mid = held(x, "Old", ["secret"], day=50)
    x.store.retire(30, now=x.clock())
    assert "It is not kept any more." in session.run_tool(x.ms, {"action": "read", "meeting": mid})
