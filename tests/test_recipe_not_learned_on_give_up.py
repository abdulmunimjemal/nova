"""Only a single action that worked is saved as a learned routine; anything else would replay wrong clicks later."""
import types

import pytest

from novakit.brain.decide import decide as dq
from novakit.hands import acting


@pytest.mark.parametrize("one_action, gives_up, ok, failed, learned", [
    (0.9, 0.1, True, False, True), (0.1, 0.1, True, False, False), (0.9, 0.9, True, False, False),
    (RuntimeError("down"), 0.1, True, False, False), (0.9, 0.1, False, False, False), (0.9, 0.1, True, True, False)])
def test_only_a_single_working_action_is_learned(one_action, gives_up, ok, failed, learned):
    rec = types.SimpleNamespace(saved=False, steps=[{"do": "click"}], request="open my downloads folder")
    rec.finish = lambda ok, final_view=None: setattr(rec, "saved", ok) or ok
    b = types.SimpleNamespace(rec=rec, rec_failed=failed, last_view="",
                              decider=dq.FakeDecider({"one_action": one_action, "gives_up": gives_up}),
                              history=[{"role": "assistant", "content": [{"type": "text", "text": "The reply."}]}])
    for n in ("finish_recording", "_last_reply_text"):
        setattr(b, n, types.MethodType(getattr(acting.BrainHandsMixin, n), b))
    t = b.finish_recording(ok)
    if t:
        t.join(5)
    assert rec.saved is learned
