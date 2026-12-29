"""Forgetting on request removes a thing everywhere: what is known about it and its older versions, the lines of past
conversations that hold it, those conversations' titles and summaries, its words in every search index and in the log,
and the next conversation's prompt. Everything else stays."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory.memory import Memory, recall_context, run_memory_tool  # noqa: E402
from novakit.core.store import Store  # noqa: E402

EX = [{"name": "Rory", "type": "person", "relation": "ex"}]


def everything(st) -> str:
    """Every text column of every table, as one string."""
    out = []
    for t in [r["name"] for r in st._all("SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE "
                                         "'%fts5%' AND name NOT LIKE '%fts%'")]:
        for row in st._all(f'SELECT * FROM "{t}"'):
            out += [str(v) for v in row.values() if isinstance(v, str)]
    return "\n".join(out)


def found_by_search(st, term: str) -> list[str]:
    hits = []
    for t in [r["name"] for r in st._all("SELECT name FROM sqlite_master WHERE type = 'table' AND sql LIKE '%fts5%'")]:
        if st._all(f'SELECT rowid FROM "{t}" WHERE "{t}" MATCH ?', (f'"{term}"',)):
            hits.append(t)
    return hits


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    s1 = st.start_session()
    m1 = st.add_message(s1, "user", "my ex Rory texted me again today, so annoying")
    st.add_message(s1, "nova", "That sounds draining. Do you want to talk about what Rory said?")
    m3 = st.add_message(s1, "user", "anyway, I made a green curry last night and it was good")
    st.end_session(s1, title="Rory texting again and a green curry",
                   summary="Sam said Rory, their ex, texted again. Sam also made a good green curry.")
    old = mem.remember("Sam's ex Rory texts them now and then.", about=EX, importance=3, session=s1, messages=[m1])
    new = mem.relate(old, "change", "Sam's ex Rory texted again on Mon 2 Nov 2026.", session=s1, messages=[m1])
    curry = mem.remember("Sam made a good green curry.", kind="event", importance=3, session=s1, messages=[m3])
    s2 = st.start_session()
    st.add_message(s2, "user", "what should I cook tonight?")
    st.end_session(s2, title="Dinner ideas", summary="Sam asked what to cook; Nova suggested a Thai curry.")
    return st, mem, {"s1": s1, "s2": s2, "old": old, "new": new, "curry": curry, "m3": m3}


def test_forget_by_tool_leaves_nothing_behind_and_keeps_the_rest(env):
    st, mem, ids = env
    now = st.start_session()
    st.add_message(now, "user", "please forget everything about my ex")
    out = run_memory_tool("forget", {"items": ["ex Rory texted"], "words": ["Rory"]}, mem, None, st, now)
    assert out.startswith("Forgotten: 2 things")                       # the item and the version it replaced
    assert "Rory" not in everything(st) and not found_by_search(st, "Rory")
    assert "texted" not in everything(st) and not found_by_search(st, "texted")
    assert "Rory" not in mem.active_block() and "Rory" not in recall_context(mem, st, "what about Rory?", past=True)
    assert [e["name"] for e in mem.entities() if e["type"] != "self"] == []
    assert mem.item(ids["curry"])["text"] == "Sam made a good green curry."              # neighbours intact
    assert "green curry" in st.session_messages(ids["s1"])[2]["text"]
    assert st.get_session(ids["s2"])["summary"].startswith("Sam asked what to cook")  # not about it: untouched
    assert st.get_session(ids["s1"])["summary"] == ""                                  # rewritten by a later step
    assert {r["action"] for r in st._all("SELECT action FROM memory_log WHERE memory_id = ?", (ids["old"],))} >= {
        "forget"}


def test_forget_by_words_wipes_talk_but_not_what_is_known(env):
    st, mem, ids = env
    mem.forget([], "reflect", words=["green curry"])
    talk = [m["text"] for s in (ids["s1"], ids["s2"]) for m in st.session_messages(s)]
    assert not any("curry" in t for t in talk) and "messages_fts" not in found_by_search(st, "green curry")
    assert st.get_session(ids["s1"])["summary"] == "" and st.get_session(ids["s2"])["summary"].endswith("Thai curry.")
    assert mem.item(ids["curry"])["text"] == "Sam made a good green curry."   # the model named no item: it stays
    assert "Rory" in st.session_messages(ids["s1"])[0]["text"] and mem.item(ids["new"])        # the rest stays


def test_a_remark_goes_but_the_person_and_the_lines_about_them_stay(env):
    st, mem, ids = env
    st.add_message(ids["s2"], "user", "Rory helped me move house, which was kind")
    kind = mem.remember("Rory helped Sam move house.", about=EX, importance=3)
    mem.forget([ids["new"]], "said", words=["Rory"], sessions=[ids["s2"]])
    assert mem.item(kind) and [e["name"] for e in mem.entities() if e["type"] != "self"] == ["Rory"]
    assert any("helped me move" in m["text"] for m in st.session_messages(ids["s2"]))
    assert st.WIPED in st.session_messages(ids["s1"])[0]["text"]        # the line the remark came from goes


def test_the_tool_takes_a_person_by_name_as_the_people_list_shows_it(env):
    st, mem, ids = env
    out = run_memory_tool("forget", {"items": ["Rory, ex"], "words": []}, mem, None, st, None)
    assert out.startswith("Forgotten: 2 things") and mem.item(ids["curry"])


def test_the_tool_says_when_it_finds_nothing(env):
    st, mem, _ = env
    out = run_memory_tool("forget", {"items": ["zebra"], "words": []}, mem, None, st, None)
    assert out.startswith("Nothing forgotten") and "recall" in out
    assert "Rory" in everything(st)


def test_without_words_the_answer_to_a_forgotten_line_goes_with_it(env):
    st, mem, ids = env
    s = st.start_session()
    said = st.add_message(s, "user", "worst date ever, two hours about crypto")
    st.add_message(s, "nova", "Oh no, two hours of crypto sounds rough.")
    st.add_message(s, "user", "the cafe was lovely though")
    date = mem.remember("Sam had a bad first date.", kind="event", session=s, messages=[said])
    mem.forget([date])
    assert not found_by_search(st, "crypto") and found_by_search(st, "lovely")


def test_the_key_behind_the_forgotten_marks_is_readable_only_by_the_person_and_kept_out_of_the_database(tmp_path):
    import os
    from novakit.brain.memory.memory import run_memory_tool
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    mem.remember("Sam's ex Rory texted again.", about=[{"name": "Rory", "type": "person", "relation": "ex"}])
    run_memory_tool("forget", {"items": ["Rory"], "words": ["Rory"]}, mem, None, st)
    key = tmp_path / "forget.key"
    assert key.exists() and os.stat(key).st_mode & 0o777 == 0o600
    assert key.read_text().strip() not in (tmp_path / "nova.db").read_bytes().decode("latin-1")
    assert mem.forgotten_words("did Rory call?")                     # with the key, the mark still works
