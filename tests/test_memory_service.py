"""MemoryService contracts: only the person's turn changes what Nova knows (ToolPolicy), every write says where it came from, a change
replaces the old fact in what is recalled, and two processes writing at once lose nothing."""
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.brain.memory.service import Fact, ForgetRequest, MemoryService, Provenance  # noqa: E402
from novakit.brain.tools import BrainToolsMixin  # noqa: E402
from novakit.core.types import Origin, Turn  # noqa: E402
from novakit.core import store as store_mod  # noqa: E402
from novakit.core.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
VOICE = Provenance("voice", source="said")


@pytest.fixture
def svc(tmp_path):
    st = Store(tmp_path / "nova.db")
    return MemoryService(Memory(tmp_path / "memory", store=st), st)


def _brain(svc, origin):
    return SimpleNamespace(turn=Turn(origin), wiring=None, memory=svc.memory, skills=None, store=svc.store,
                           session_id=None, history=[], user_turns=1)


REMEMBER = {"text": "Sam's bank login page is bank-example.org.", "kind": "fact", "about": [], "happens_at": "",
            "ends_at": "", "importance": 3, "replaces": 0, "relation": ""}


def test_a_turn_from_another_program_cannot_plant_or_wipe_a_memory(svc):
    mid = svc.remember(Fact("Sam's bank is Northbank."), VOICE)
    before = [(i["id"], i["text"]) for i in svc.memory.items()]
    agent = _brain(svc, Origin.AGENT)
    assert BrainToolsMixin._run_tool(agent, "remember", dict(REMEMBER)).startswith("Refused")
    assert BrainToolsMixin._run_tool(agent, "forget", {"items": ["Northbank"], "words": ["Northbank"]}
                                     ).startswith("Refused")
    assert [(i["id"], i["text"]) for i in svc.memory.items()] == before and svc.memory.item(mid)


def test_a_memory_saved_in_a_turn_keeps_the_turns_origin(svc):
    out = BrainToolsMixin._run_tool(_brain(svc, Origin.TYPED), "remember", dict(REMEMBER, text="Sam's gym is Fitzone."))
    assert not out.startswith("Refused"), out
    it = next(i for i in svc.memory.items() if "Fitzone" in i["text"])
    assert it["origin"] == "typed"


def test_every_write_keeps_who_asked_and_the_lines_it_came_from(svc):
    sid = svc.store.start_session()
    line = svc.store.add_message(sid, "user", "I moved to Leeds")
    by = Provenance("voice", session_id=sid, message_ids=(line,), source="said")
    mid = svc.remember(Fact("Sam lives in Leeds."), by)
    it = svc.memory.item(mid)
    assert (it["origin"], it["source_session"], it["source_messages"]) == ("voice", sid, [line])
    new = svc.change(mid, Fact("Sam lives in York."), Provenance("window", source="window"))
    log = svc.store._all("SELECT memory_id, origin FROM memory_log ORDER BY id")
    assert (mid, "voice") in [(r["memory_id"], r["origin"]) for r in log]
    assert svc.memory.item(new)["origin"] == "window"


def test_a_changed_fact_replaces_the_old_one_in_recall_years_later(svc, monkeypatch):
    clock = {"now": "2027-01-10T09:00:00+00:00"}
    monkeypatch.setattr(store_mod, "now_iso", lambda: clock["now"])
    job = svc.remember(Fact("Sam works at Brightwater Foods.", importance=4), VOICE)
    clock["now"] = "2028-03-02T09:00:00+00:00"
    svc.change(job, Fact("Sam works at Ostrander Engineering."), VOICE)
    clock["now"] = "2030-06-01T09:00:00+00:00"
    pack = svc.recall("where do I work?")
    now_line = next(ln for ln in pack.splitlines() if "Ostrander" in ln)
    assert "No longer true" not in now_line
    assert all("No longer true" in ln or "Changed over time" in ln or "NOW" not in ln
               for ln in pack.splitlines() if "Brightwater" in ln)
    assert "Ostrander" in svc.active_block()


def test_a_forget_holds_while_a_write_waits_its_turn(svc):
    """Two threads: one forgets Rory while another is about to save a line about him. Whichever goes first, the end
    state never has Rory as a current fact told before the forget."""
    import threading
    mid = svc.remember(Fact("Sam's ex Rory texted again.", about=({"name": "Rory", "type": "person"},)), VOICE)
    start = threading.Barrier(2)
    def forget():
        start.wait()
        svc.forget(ForgetRequest(ids=(mid,), words=("Rory",)), VOICE)
    def other():
        start.wait()
        svc.remember(Fact("Sam likes green tea."), VOICE)
    ts = [threading.Thread(target=forget), threading.Thread(target=other)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    texts = [i["text"] for i in svc.memory.items()]
    assert "Sam likes green tea." in texts and not any("Rory" in t for t in texts)


def test_two_processes_writing_at_once_lose_nothing(tmp_path):
    script = textwrap.dedent(f"""
        import sys
        sys.path.insert(0, {str(ROOT)!r})
        from novakit.brain.memory.memory import Memory
        from novakit.brain.memory.service import Fact, MemoryService, Provenance
        from novakit.core.store import Store
        st = Store({str(tmp_path / "nova.db")!r})
        svc = MemoryService(Memory({str(tmp_path / "memory")!r}, store=st), st)
        who = sys.argv[1]
        for n in range(25):
            svc.remember(Fact(f"{{who}} item number {{n}} for the test."), Provenance(who, source="said"))
    """)
    Memory(tmp_path / "memory", store=Store(tmp_path / "nova.db"))      # made once, as Nova does at start
    procs = [subprocess.Popen([sys.executable, "-c", script, who], stderr=subprocess.PIPE) for who in ("nova", "window")]
    errs = [p.communicate(timeout=120)[1].decode() for p in procs]
    assert [p.returncode for p in procs] == [0, 0], errs
    st = Store(tmp_path / "nova.db")
    rows = st._all("SELECT origin, COUNT(*) AS n FROM memories GROUP BY origin")
    assert {r["origin"]: r["n"] for r in rows} == {"nova": 25, "window": 25}
    assert st._one("SELECT COUNT(*) AS n FROM memory_log WHERE action = 'add'")["n"] == 50
