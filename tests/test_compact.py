"""Context compaction (offline)."""
from novakit.brain import compact


def _h():
    h = []
    for i in range(10):
        h.append({"role": "user", "content": [{"type": "text", "text": f"request {i}"}]})
        h.append({"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "x"},
                                                   {"type": "tool_use", "id": f"t{i}", "name": "act", "input": {}}]})
        h.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "VIEW " * 300}]})
        h.append({"role": "assistant", "content": [{"type": "text", "text": f"done {i}"}]})
    return h


def test_cut_point_never_splits_a_tool_pair():
    h = _h()
    cut = compact.cut_point(h)
    assert h[cut]["role"] == "user" and h[cut]["content"][0]["type"] == "text"


def test_clean_tail_drops_thinking_and_stale_views():
    h = _h()
    tail = compact.clean_tail(h[compact.cut_point(h, keep=12):])
    assert not any(b.get("type") == "thinking" for m in tail for b in m["content"])
    results = [b for m in tail for b in m["content"] if b.get("type") == "tool_result"]
    assert results[-1]["content"].startswith("VIEW")                      # the newest view stays
    assert any("old screen view removed" in str(r["content"]) for r in results[:-2])


def test_apply_swaps_in_the_summary():
    h = _h()
    c = compact.Compactor(lambda: None, lambda: "m", lambda: 10)
    cut = compact.cut_point(h)
    c.ready = (cut, "GOAL: test")
    new = c.apply(h)
    assert new[0]["role"] == "user" and "GOAL: test" in new[0]["content"][0]["text"]
    assert new[1]["role"] == "assistant" and new[2]["role"] == "user"
    assert len(new) == 2 + len(h) - cut
    roles = [m["role"] for m in new]
    assert all(a != b for a, b in zip(roles, roles[1:]))                  # strict alternation


def test_estimate_grows_with_history():
    assert compact.estimate(_h()) > compact.estimate(_h()[:4]) > 0


def test_prune_stale_keeps_structure():
    h = _h()
    h[2]["content"][0]["content"] = [{"type": "text", "text": "shot"}, {"type": "image", "source": {}}]
    n = compact.prune_stale(h)
    assert n > 0 and compact.estimate(h) < compact.estimate(_h())
    assert not any(b.get("type") == "thinking" for m in h for b in m["content"])
    assert all(b.get("type") != "image" for m in h for b in m["content"])
    assert h[6]["content"][0]["content"].endswith("[old view removed]")
    assert compact.prune_stale(h) == 0                     # idempotent: the cached prefix is not touched again


def test_a_long_conversation_is_summarised_in_the_background_and_swapped_in_between_turns():
    import threading
    asked, done = [], threading.Event()

    class Client:
        messages = property(lambda self: self)

        def create(self, **kw):
            asked.append(kw)
            done.set()
            return type("R", (), {"content": [type("B", (), {"type": "text", "text": "GOAL: the report"})()]})()

    c = compact.Compactor(Client, lambda: "m", lambda: 1000)
    assert not c.maybe_start(_h()[:4])                                    # short: nothing to do
    h = _h()
    assert c.maybe_start(h) and done.wait(5)
    for _ in range(100):
        if c.ready:
            break
        threading.Event().wait(0.01)
    new = c.apply(h)
    assert "GOAL: the report" in new[0]["content"][0]["text"] and len(new) < len(h)
    assert c.apply(new) is None                                           # used once
