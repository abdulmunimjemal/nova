"""The turn's clock: the "(time in ms" line reads as it always did, and the waits and new prompt blocks are what the
loop really waited on and sent. A fake clock: nothing sleeps."""
from novakit.app.stageclock import StageClock


class Tick:
    def __init__(self, t=10.0):
        self.t = t

    def __call__(self):
        return self.t


def test_the_turn_line_reads_as_before_from_the_same_marks():
    t = Tick(10.0)
    c = StageClock(10.0, end_ms=320, clock=t)
    t.t = 10.1
    c.mark("checked")
    line = c.line({"request_at": 10.3, "first_token_at": 11.5}, 11.6)
    assert line == "  (time in ms: silence 320, hearing and checks 100, screen and context 200, model 1200, voice 100)"
    assert c.line({"request_at": 10.3}, 11.6) == ""          # no first token: no line rather than a wrong one


def test_waits_add_up_per_name_and_the_largest_comes_first():
    t = Tick(0.0)
    c = StageClock(0.0, clock=t)
    with c.wait("order"):
        t.t += 0.008
    with c.wait("road"):
        t.t += 0.120
    with c.wait("order"):
        t.t += 0.004
    assert round(c.waits["order"]) == 12 and round(c.waits["road"]) == 120
    assert c.detail().startswith("  (turn waits in ms: road 120, order 12")


def test_a_wait_that_fails_is_still_counted():
    t = Tick(0.0)
    c = StageClock(0.0, clock=t)
    try:
        with c.wait("transcribe"):
            t.t += 0.5
            raise RuntimeError("speech model gone")
    except RuntimeError:
        pass
    assert round(c.waits["transcribe"]) == 500


def test_new_prompt_blocks_are_sized_per_name():
    c = StageClock(0.0, clock=Tick())
    c.block("view", {"type": "text", "text": "x" * 4000})
    c.block("said", {"type": "text", "text": "open Safari"})
    c.block("view", {"type": "image", "source": {}})          # a picture has no text to count here
    assert c.blocks == {"view": 1000, "said": 3}
    assert "new prompt in tokens: view 1000, said 3" in c.detail()
    assert StageClock(0.0, clock=Tick()).detail() == ""
