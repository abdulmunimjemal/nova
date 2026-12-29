"""Found by a break-it pass: a forget that lands while a past conversation is being learned from must stay forgotten.

The learning step reads a finished conversation, then waits seconds for the model. If the person says "forget Rory" in
that time, what the model sends back about Rory must not be written back afterwards."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


from novakit.brain.memory import reflect as R  # noqa: E402
from novakit.brain.memory.memory import Memory, run_memory_tool  # noqa: E402
from novakit.brain.memory.skills import Skills  # noqa: E402
from novakit.core.store import Store  # noqa: E402
from novakit.settings import Settings  # noqa: E402


def test_forget_during_learning_is_not_undone(tmp_path):
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    sid = st.start_session()
    m1 = st.add_message(sid, "user", "my ex Rory texted me again today, so annoying")
    st.add_message(sid, "nova", "That sounds draining.")
    st.end_session(sid)

    def model_answers(_request):
        # meanwhile, in the conversation going on now, the person asks to forget him
        now = st.start_session()
        st.add_message(now, "user", "forget everything about Rory")
        out = run_memory_tool("forget", {"items": [], "words": ["Rory"]}, mem, None, st, now)
        assert out.startswith("Forgotten")
        return {"title": "Rory texting again", "summary": "Sam's ex Rory texted again.",
                "memories": [{"relation": "add", "target_id": 0, "kind": "event", "text": "Sam's ex Rory texted again.",
                              "cues": "", "about": [{"name": "Rory", "type": "person", "relation_to_user": "ex",
                                                     "role": "about"}],
                              "importance": 3, "happens_at": "", "precision": "", "valid_from": "", "date_from": "",
                              "said_in": [m1], "private": False}],
                "came_up": [], "follow_ups": [], "forgotten": [],
                "skill": {"action": "none", "name": "", "description": "", "body": ""}}

    class Client:
        messages = SimpleNamespace(create=lambda **kw: SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(model_answers(kw)))]))

    cfg = Settings(tmp_path / "settings.json")
    cfg.update({"learning.update_check": False})
    R.reflect(st, mem, Skills(tmp_path / "skills"), lambda: Client(), sid, settings=cfg)

    assert not [i["text"] for i in mem.current() if "Rory" in i["text"]]
    assert "Rory" not in (st.get_session(sid)["summary"] + st.get_session(sid)["title"])
