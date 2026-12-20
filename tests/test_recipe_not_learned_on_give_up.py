"""Only a single action that worked is saved as a learned task: an answer, a long task or a failed try would replay
its clicks and say "Done." next time. The fast model judges it. Fakes only."""
import types

import pytest

from novakit.brain.decide import decide as dq
from novakit.hands import acting


class _Rec:
    def __init__(self):
        self.saved, self.steps, self.request = False, [{"do": "click"}], "open my downloads folder"

    def finish(self, ok, final_view=None):
        self.saved = ok
        return ok


def _learned(one_action, gives_up, ok=True, failed=False):
    d = dq.FakeDecider({"one_action": one_action, "gives_up": gives_up})
    b = types.SimpleNamespace(rec=_Rec(), rec_failed=failed, last_view="", decider=d,
                              history=[{"role": "assistant", "content": [{"type": "text", "text": "The reply."}]}])
    for n in ("finish_recording", "_last_reply_text"):
        setattr(b, n, types.MethodType(getattr(acting.BrainHandsMixin, n), b))
    rec, t = b.rec, b.finish_recording(ok)
    if t:
        t.join(5)
        assert "open my downloads folder" in d.calls[0][1] and "The reply." in d.calls[0][1]
    return rec.saved


def test_a_single_action_that_worked_is_learned():
    assert _learned(0.9, 0.1) is True


@pytest.mark.parametrize("one_action, gives_up", [(0.1, 0.1), (0.9, 0.9), (None, None), (RuntimeError("down"), 0.1)])
def test_anything_else_is_not(one_action, gives_up):
    assert _learned(one_action, gives_up) is False


def test_a_failed_run_is_not_even_asked_about():
    assert _learned(0.9, 0.1, ok=False) is False and _learned(0.9, 0.1, failed=True) is False


def test_typed_request_is_found_behind_a_long_view():
    from novakit.hands import screen_run
    from novakit.core import user as user_profile
    who = user_profile.fill("{User}")
    content = [{"type": "text", "text": "[context] Thursday"},
               {"type": "text", "text": "[I already ran the saved routine for this request]\n" + "x " * 900},
               {"type": "text", "text": f"{who} typed in Nova's command box: play tic tac toe until the game is over"}]
    req = screen_run.request_text(content)
    assert req == "play tic tac toe until the game is over"
