"""Notes after a meeting: every point is proven by what was said, nothing is invented, and failures wait. Scripted model."""
import json
from pathlib import Path

from novakit.assistant.meeting import notes as notes_mod
from novakit.assistant.meeting.pages import forget
from novakit.brain.memory.wiki import Wiki
from tests.meeting_fakes import Client, make, prompt

SAID = [("them", "Welcome, today we talk about the launch of the new shop and what is still missing for it."),
        ("them", "Sam, can you finish the payment page until Friday the first of May?"),
        ("me", "Yes, I will finish the payment page on Friday, if the bank answers."),
        ("them", "Then we launch on Monday the fourth, that is decided."),
        ("them", "Nobody knows yet who pays for the photos, let us come back to that.")]


def answer(**changes):
    p = {"text": "Launch on Monday the 4th.", "lines": [4], "quote": "we launch on Monday the fourth"}
    return json.dumps({
        "title": "Shop launch", "summary_line": "Launch on Monday the 4th.", "summary": "The shop launches on Monday.",
        "topics": [{"title": "Launch", "points": [p]}], "decisions": [p],
        "actions": [{"text": "Finish the payment page", "owner": "Sam", "mine": True, "due": "2026-05-01", "stated": True,
                     "lines": [3], "quote": "I will finish the payment page on Friday"}],
        "questions": [{"text": "Who pays for the photos?", "lines": [5], "quote": "who pays for the photos"}],
        "still_open": [], **changes})


def meeting(x, said=SAID, **fields):
    mid = x.store.create(**{"app": "zoom.us", "started": x.clock() - 600, "ended": x.clock(), "state": "done", **fields})
    x.store.add_lines(mid, [{"id": i, "t0": i * 10, "t1": i * 10 + 5, "channel": c, "text": t} for i, (c, t) in enumerate(said, 1)])
    return mid


def write(x, mid, **kw):
    x.ms.notes.write(mid, **kw)
    x.ms.notes.wait_idle()
    return x.store.get(mid), x.store.notes(mid)


def test_notes_are_written_and_the_users_actions_proposed(tmp_path):
    x = make(tmp_path, Client([answer()]))
    mid = meeting(x)
    x.store.add_mark(mid, 33.0, "ask the bank  AGAIN, noon")
    m, notes = write(x, mid)
    assert m["notes_state"] == "ready" and m["title"] == "Shop launch" and m["summary_line"] == "Launch on Monday the 4th."
    assert notes["body"]["my_notes"] == [{"text": "ask the bank  AGAIN, noon", "t": 33.0}]        # word for word
    [a] = x.store.actions(mid)
    assert a["mine"] and a["state"] == "proposed" and a["due"] == "2026-05-01" and x.store.s._all("SELECT * FROM tasks") == []
    assert x.told == ["Notes for Shop launch are ready"]
    assert [e["state"] for e in x.kinds("meeting.notes")] == ["writing", "ready"]
    assert x.client.calls[0]["model"] == "smart" and m["cost_usd"] > 0


def test_what_nobody_said_is_left_out(tmp_path):
    made_up = {"text": "The budget is a million.", "lines": [1], "quote": "the budget is one million dollars"}
    wrong_line = {"text": "Photos are open.", "lines": [1, 99], "quote": "Nobody knows yet who pays for the photos"}
    action = {"text": "Hire a team", "owner": "Alex", "mine": False, "due": "soon", "stated": True, "lines": [2], "quote": "hire ten people"}
    x = make(tmp_path, Client([answer(topics=[{"title": "Money", "points": [made_up]}, {"title": "Photos", "points": [wrong_line]}],
                                      decisions=[made_up], actions=[action])]))
    mid = meeting(x)
    _, notes = write(x, mid)
    assert [t["title"] for t in notes["body"]["topics"]] == ["Photos"] and notes["body"]["decisions"] == []
    assert notes["body"]["topics"][0]["points"][0]["lines"] == [5]                                # the line that says it
    [a] = x.store.actions(mid)
    assert not a["confirmed"] and a["quote"] == "" and a["due"] is None


def test_too_little_was_said(tmp_path):
    x = make(tmp_path)
    m, notes = write(x, meeting(x, SAID[:1]))
    assert m["notes_state"] == "none" and "Too little" in m["notes_reason"] and notes is None and x.client.calls == []


def test_notes_can_be_turned_off(tmp_path):
    x = make(tmp_path, notes=False)
    m, _ = write(x, meeting(x))
    assert m["notes_state"] == "none" and x.client.calls == []


def test_a_wrong_shape_is_repaired_once_and_then_a_summary_is_kept(tmp_path):
    x = make(tmp_path, Client(["no json", answer()]))
    _, notes = write(x, meeting(x))
    assert notes["body"]["title"] == "Shop launch" and len(x.client.calls) == 2
    x.client.answers = ["{}", "still not", "They launch on Monday.\nThe rest is open."]
    _, notes = write(x, meeting(x))
    assert notes["body"]["summary_line"] == "They launch on Monday." and notes["body"]["summary"] == "The rest is open."


def test_notes_wait_for_the_model_and_then_the_fast_one_writes(tmp_path):
    x = make(tmp_path, Client([RuntimeError("down")] * 3 + [answer()]))
    mid = meeting(x)
    m, _ = write(x, mid)
    assert m["notes_state"] == "waiting"
    for wait in notes_mod.RETRY_S:
        x.ms.notes.tick()                                     # too early: nothing happens
        x.clock.t += wait
        x.ms.notes.tick()
        x.ms.notes.wait_idle()
    m = x.store.get(mid)
    assert m["notes_state"] == "ready" and "fast model" in m["notes_reason"]
    assert [c["model"] for c in x.client.calls] == ["smart"] * 3 + ["fast"]


def test_without_credit_the_notes_wait_for_as_long_as_it_takes(tmp_path):
    x = make(tmp_path, Client(default=RuntimeError("credit")))
    x.parts.problem_of = lambda e: "The account is out of credit."
    mid = meeting(x)
    write(x, mid)
    for _ in range(6):
        x.clock.t += 1800
        x.ms.notes.tick()
        x.ms.notes.wait_idle()
    assert x.store.get(mid)["notes_state"] == "waiting" and x.store.get(mid)["notes_reason"] == "The account is out of credit."
    x.client.default = answer()
    again = type(x.ms)(x.parts)                               # Nova was restarted in between
    again.notes.resume()
    again.notes.wait_idle()
    assert x.store.get(mid)["notes_state"] == "ready"


def test_a_transcript_that_is_not_stored_still_gets_notes(tmp_path):
    x = make(tmp_path, Client([answer()]), store="notes_only")
    lines = [{"id": i, "t0": i, "t1": i, "channel": c, "text": t} for i, (c, t) in enumerate(SAID, 1)]
    mid = x.store.create(started=x.clock(), state="done")
    _, notes = write(x, mid, lines=lines)
    assert notes["body"]["decisions"] and x.store.lines(mid) == []


def test_writing_again_keeps_the_title_and_works_without_the_transcript(tmp_path):
    x = make(tmp_path, Client([answer(), answer(title="Other", summary="Short.")]))
    mid = meeting(x, title="My title", title_by="user")
    write(x, mid)
    x.store.s._exec("DELETE FROM meeting_lines")
    m, notes = write(x, mid, instruction="shorter")
    assert notes["version"] == 2 and notes["body"]["summary"] == "Short." and notes["body"]["decisions"]
    assert m["title"] == "My title" and "WRITE THEM AGAIN LIKE THIS: shorter" in prompt(x.client.calls[1])
    assert len(x.told) == 1


def test_what_was_open_last_time_is_carried_over(tmp_path):
    x = make(tmp_path, Client([answer(), answer(still_open=[1, 7])]))
    first = meeting(x, series_key="shop", started=1000.0)
    write(x, first)
    _, notes = write(x, meeting(x, series_key="shop"))
    assert "1. Who pays for the photos?" in prompt(x.client.calls[1]) and "Sam: Finish the payment page" in prompt(x.client.calls[1])
    assert [p["text"] for p in notes["body"]["still_open"]] == ["Who pays for the photos?"]


def test_a_very_long_meeting_is_read_in_halves(tmp_path, monkeypatch):
    monkeypatch.setattr(notes_mod, "LONG_CHARS", 250)
    x = make(tmp_path, Client(default=answer()))
    _, notes = write(x, meeting(x))
    assert len(x.client.calls) > 2 and "Make one set of notes" in prompt(x.client.calls[-1]) and notes["body"]["decisions"]


# ---- the pages
PICKED = json.dumps({"people": [{"name": "Maya", "page": ""}], "projects": [{"name": "Shop", "page": "projects/unknown.md"}]})


def updated(rel, *more):
    proof = f"([Shop launch, 00:40](../{rel}))"
    return json.dumps({"pages": [
        {"path": "people/maya.md", "what": "Runs the shop launch", "text": f"# Maya\n\n- Decided the launch {proof}\n- Is rich"},
        {"path": "projects/shop.md", "what": "The new shop", "text": f"# Shop\n\n- Launch on the 4th {proof}"}, *more]})


def test_a_meeting_becomes_linked_pages(tmp_path):
    x = make(tmp_path, pages=True)
    mid = meeting(x)
    rel = "meetings/{:%Y-%m-%d}-shop-launch.md".format(notes_mod.datetime.fromtimestamp(x.clock() - 600))
    outside = {"path": "../../settings.md", "what": "x", "text": "# x"}
    x.client.answers = [answer(), PICKED, updated(rel, outside)]
    m, _ = write(x, mid)
    wiki = x.ms.pages.wiki
    assert m["page"] == str(wiki.path(rel)) and wiki.pages() == [rel, "people/maya.md", "projects/shop.md"]
    page = wiki.read(rel)
    assert '- Launch on Monday the 4th. (00:40, "we launch on Monday the fourth")' in page and f"[raw](../raw/{mid}.md)" in page
    assert "- Finish the payment page [Sam, by 2026-05-01]" in page and "[4] 00:40 them: Then we launch" in wiki.read(f"raw/{mid}.md")
    assert "Is rich" not in wiki.read("people/maya.md") and not (tmp_path / "settings.md").exists()
    assert "Runs the shop launch" in wiki.read("index.md")
    # edited notes: the page follows, and what a person added to it stays
    with Path(m["page"]).open("a") as f:
        f.write("- Call the florist\n")
    x.store.add_notes(mid, {"summary": "Moved to June."}, by="user")
    x.ms.pages.write(mid, others=False)
    assert "Moved to June." in wiki.read(rel) and "- Call the florist" in wiki.read(rel)
    # the transcript goes after its days, the pages stay; deleting the meeting takes all of it
    x.store.s._exec("DELETE FROM meeting_lines")
    x.ms.pages.retire()
    assert wiki.read(f"raw/{mid}.md") == "" and wiki.read(rel)
    forget(wiki, x.store.get(mid))
    assert wiki.pages() == []


def test_the_pages_survive_a_model_that_does_not_answer(tmp_path):
    x = make(tmp_path, Client([answer()], default=RuntimeError("down")), pages=True)
    m, _ = write(x, meeting(x))
    assert Path(m["page"]).exists() and m["notes_state"] == "ready"


def test_nothing_is_remembered_when_it_is_turned_off(tmp_path):
    x = make(tmp_path, Client([answer()]), pages=True, remember=False)
    m, _ = write(x, meeting(x))
    assert m["page"] is None and not Wiki(tmp_path / "wiki").dir.exists()
