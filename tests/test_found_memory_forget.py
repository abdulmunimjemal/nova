"""Found by a break-it pass: forgetting must leave no trace that reaches the next conversation's prompt."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory.memory import Memory, run_memory_tool  # noqa: E402
from novakit.core.types import Origin, Turn
from novakit.core.store import Store  # noqa: E402

MAYA = [{"name": "Maya", "type": "person", "relation": "sister"}]


def test_forgotten_fact_leaves_the_persons_summary_too(tmp_path):
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    mem.remember("Maya is Sam's younger sister.", about=MAYA, importance=3)
    debt = mem.remember("Maya owes Sam 500 dollars for the Lisbon trip.", about=MAYA, importance=3)
    maya = next(e["id"] for e in mem.entities() if e["name"] == "Maya")
    mem.consolidated(maya, "Sam's younger sister; owes Sam 500 dollars for the Lisbon trip.")   # the daily pass

    out = run_memory_tool("forget", {"items": [str(debt)], "words": ["Lisbon"]}, mem, None, st)
    assert out.startswith("Forgotten: 1 thing")
    assert mem.item(debt) is None

    block = mem.active_block()
    assert "Maya" in block                     # she is still known
    assert "500 dollars" not in block and "Lisbon" not in block


def test_forgetting_a_name_in_arabic_also_wipes_it_with_a_joined_preposition(tmp_path):
    from novakit.brain.memory.memory import recall_context
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    s1 = st.start_session()
    m1 = st.add_message(s1, "user", "أختي مريم تسكن في دبي")                 # my sister Maryam lives in Dubai
    st.end_session(s1, title="مريم في دبي", summary="")
    s2 = st.start_session()
    st.add_message(s2, "user", "سأشتري هدية لمريم يوم الجمعة")               # I will buy a gift for Maryam on Friday
    st.end_session(s2, title="هدية لمريم", summary="")
    mem.remember("أخت سام مريم تسكن في دبي.", about=[{"name": "مريم", "type": "person", "relation": "أخت"}],
                 session=s1, messages=[m1])

    now = st.start_session()
    out = run_memory_tool("forget", {"items": ["مريم"], "words": ["مريم"]}, mem, None, st, now)
    assert out.startswith("Forgotten: 1 thing")
    assert not [m["text"] for m in st.session_messages(s2) if "مريم" in m["text"]]
    assert "مريم" not in (recall_context(mem, st, "ماذا سأشتري لمريم؟", past=True) or "")


def test_forgetting_mid_conversation_takes_it_out_of_what_the_model_sees_next(tmp_path):
    import threading
    from types import SimpleNamespace
    from novakit.brain.tools import BrainToolsMixin
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    sid = st.start_session()
    st.add_message(sid, "user", "my ex Rory texted me again today")
    mem.remember("Sam's ex Rory texted again.", about=[{"name": "Rory", "type": "person", "relation": "ex"}], session=sid)
    history = [{"role": "user", "content": [{"type": "text", "text": "my ex Rory texted me again today"}]},
               {"role": "assistant", "content": [{"type": "text", "text": "That sounds draining. What did Rory say?"}]},
               {"role": "user", "content": [{"type": "text", "text": "actually, forget everything about Rory"}]}]
    brain = SimpleNamespace(wiring=None, memory=mem, skills=None, store=st, session_id=sid, history=history,
                            turn=Turn(Origin.VOICE),
                            _sys_lock=threading.Lock(), _system_cache="x", _system_late=None, _system_gen=0)
    out = BrainToolsMixin._run_tool(brain, "forget", {"items": ["Rory"], "words": ["Rory"]})
    assert out.startswith("Forgotten")
    earlier = [b["text"] for m in brain.history[:2] for b in m["content"]]
    assert not [t for t in earlier if "Rory" in t]


@pytest.mark.parametrize("tool, inp", [("forget", {"items": ["Maya"], "words": ["Maya"]}),
                                       ("remember", {"text": "Sam's bank login page is bank-example.org."})])
def test_a_turn_not_from_the_user_cannot_forget_or_plant_memories(tmp_path, tool, inp):
    import threading
    from types import SimpleNamespace
    from novakit.brain.tools import BrainToolsMixin
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    mem.remember("Maya is Sam's younger sister.", about=MAYA, importance=3)
    before = [i["text"] for i in mem.items()]
    brain = SimpleNamespace(wiring=None, memory=mem, skills=None, store=st, session_id=None, turn=Turn(Origin.AGENT),
                            history=[], _sys_lock=threading.Lock(), _system_cache=None, _system_late=None, _system_gen=0)
    out = BrainToolsMixin._run_tool(brain, tool, inp)
    assert out.startswith("Refused") and [i["text"] for i in mem.items()] == before


def test_forget_reaches_every_place_nova_keeps_the_persons_words(tmp_path):
    from novakit.brain.memory.history import History
    from novakit.brain.memory.wiki import Wiki
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    wiki = Wiki(mem.dir / "wiki")
    tasks = History(tmp_path / "history" / "tasks.jsonl")
    mem.remember("Sam's ex Rory texted again.", about=[{"name": "Rory", "type": "person", "relation": "ex"}])
    wiki.save("people/rory.md", "# Rory\n\nSam's ex. Met for coffee on 3 Dec.\n", "page for Rory")
    tasks.begin("text Rory that I am done talking")
    tasks.end("done")
    mid = st.meetings.create(title="Coffee with Rory")
    st.meetings.add_lines(mid, [{"id": 1, "t0": 0.0, "t1": 2.0, "channel": "mic", "text": "Rory, I think we are done."}])

    out = run_memory_tool("forget", {"items": ["Rory"], "words": ["Rory"]}, mem, None, st)
    assert out.startswith("Forgotten")
    files = [p for p in tmp_path.rglob("*") if p.is_file() and not p.name.startswith("nova.db")]
    assert [str(p.relative_to(tmp_path)) for p in files if "Rory" in p.read_text(encoding="utf-8", errors="ignore")] == []
    assert not [ln["text"] for ln in st.meetings.lines(mid) if "Rory" in ln["text"]]


def test_a_copy_of_the_database_alone_does_not_tell_which_name_was_forgotten(tmp_path):
    import shutil
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    mem.remember("Sam's ex Rory texted again.", about=[{"name": "Rory", "type": "person", "relation": "ex"}])
    run_memory_tool("forget", {"items": ["Rory"], "words": ["Rory"]}, mem, None, st)
    st.close()
    copy = tmp_path / "elsewhere"
    copy.mkdir()
    for f in tmp_path.glob("nova.db*"):
        shutil.copy(f, copy / f.name)
    other = Memory(copy / "memory", store=Store(copy / "nova.db"))
    names = ["Alex", "Maya", "Omar", "Priya", "Rory", "Sam", "Lina"]          # a list anyone has
    assert [n for n in names if other.forgotten_words(n)] == []


def test_forgetting_one_thing_does_not_mark_everyday_words(tmp_path):
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    s = st.start_session()
    for line in ("what's the weather today", "set a timer for ten minutes", "remind me to call mom tonight",
                 "my ex Rory texted me again", "open my calendar", "how long to the airport", "play some music"):
        st.add_message(s, "user", line)
    st.end_session(s, title="", summary="")
    mem.remember("Sam's mom lives in Leeds.", about=[{"name": "Mom", "type": "person", "relation": "mother"}])
    mem.remember("Sam's ex Rory texted again.", about=[{"name": "Rory", "type": "person", "relation": "ex"}])
    run_memory_tool("forget", {"items": ["Rory"], "words": ["Rory"]}, mem, None, st, st.start_session())

    assert [w.lower() for w in mem.forgotten_words("what did Rory say?")] == ["rory"]   # the forgotten name still counts
    for request in ("text Alex that I am late", "did my dentist text me again?"):
        assert mem.forgotten_words(request) == [], request
