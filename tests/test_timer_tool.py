"""The model's timer tool sets Nova's own timers (no Clock app, no web page)."""
from novakit.brain import tools as tools_mod


class _Timers:
    def __init__(self):
        self.items = []

    def add(self, secs, label):
        self.items.append({"label": label, "end": 1e12, "secs": secs})

    def cancel_all(self):
        n = len(self.items)
        self.items = []
        return n


def test_timer_tool_sets_and_cancels():
    t = tools_mod.BrainToolsMixin.__new__(tools_mod.BrainToolsMixin)
    t.nova = type("N", (), {"timers": _Timers()})()
    out = t.run_timer_tool({"action": "set", "minutes": 1, "label": "tea"})
    assert "tea (1 minute)" in out and t.nova.timers.items[0]["secs"] == 60
    assert "Cancelled 1 timer" in t.run_timer_tool({"action": "cancel"})
    assert "between" in t.run_timer_tool({"action": "set"})


def test_a_strict_tool_asks_for_all_its_fields():
    """The model leaves out what a strict tool does not require (20 Dec 2026: a timer without its length, 32 of 32 times)."""
    for t in tools_mod.TOOLS:
        if t.get("strict"):
            assert set(t["input_schema"]["properties"]) == set(t["input_schema"]["required"]), t["name"]
