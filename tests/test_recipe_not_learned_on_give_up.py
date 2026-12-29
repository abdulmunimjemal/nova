"""Only a single action that worked is saved as a learned routine; anything else would replay wrong clicks later."""
import types

import pytest

from novakit.brain.decide import decide as dq
from novakit.hands import acting


def learned(one_action=0.9, gives_up=0.1, keeps_secret=0.1, lasting_task=0.1, ok=True, failed=False,
            request="open my downloads folder", steps=({"do": "click", "target": {"label": "Downloads"}},)):
    rec = types.SimpleNamespace(saved=False, steps=list(steps), request=request, lasting=None)
    rec.finish = lambda ok, final_view=None, lasting=False: setattr(rec, "lasting", lasting) or setattr(rec, "saved", ok) or ok
    decider = dq.FakeDecider({"one_action": one_action, "gives_up": gives_up, "keeps_secret": keeps_secret,
                                    "lasting_task": lasting_task})
    b = types.SimpleNamespace(rec=rec, rec_failed=failed, last_view="", decider=decider,
                              history=[{"role": "assistant", "content": [{"type": "text", "text": "The reply."}]}])
    for n in ("finish_recording", "_last_reply_text"):
        setattr(b, n, types.MethodType(getattr(acting.BrainHandsMixin, n), b))
    t = b.finish_recording(ok)
    if t:
        t.join(5)
    return rec.saved, decider.calls

@pytest.mark.parametrize("kw, kept", [
    ({}, True), ({"one_action": 0.1}, False), ({"gives_up": 0.9}, False), ({"one_action": RuntimeError("down")}, False),
    ({"ok": False}, False), ({"failed": True}, False), ({"keeps_secret": 0.9}, False), ({"keeps_secret": None}, False),
    ({"lasting_task": None}, False)])
def test_only_a_single_working_action_that_keeps_no_secret_is_learned(kw, kept):
    assert learned(**kw)[0] is kept


@pytest.mark.parametrize("request_words, labels", [
    ("tap seven four one nine on the door panel", ["7", "4", "1", "9"]),
    ("put in the numbers grandma gave me for the safe app", ["3", "3", "8"]),
    ("unlock the vault screen the usual way", ["Blue", "Star", "Blue"])])
def test_whether_a_routine_keeps_a_secret_is_the_models_judgment(request_words, labels):
    """A code pressed on a keypad holds no secret field and no telling word: the fast model judges it, and sees the
    request and every step it would keep."""
    steps = [{"do": "click", "target": {"label": x}} for x in labels]
    saved, calls = learned(keeps_secret=0.95, request=request_words, steps=steps)
    (names, text, _images), = calls
    assert not saved and "keeps_secret" in names
    assert request_words in text and all(repr(x) in text for x in labels)


@pytest.mark.parametrize("lasting_task, left_to_them", [(0.9, True), (0.1, False)])
def test_a_task_the_model_judges_lasting_keeps_its_commit_for_the_user(lasting_task, left_to_them):
    seen = []
    rec = types.SimpleNamespace(steps=[{"do": "click"}], request="r")
    rec.finish = lambda ok, final_view=None, lasting=False: seen.append(lasting) or True
    decider = dq.FakeDecider({"one_action": 0.9, "gives_up": 0.1, "keeps_secret": 0.1, "lasting_task": lasting_task})
    b = types.SimpleNamespace(rec=rec, rec_failed=False, last_view="", decider=decider,
                              history=[{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}])
    for n in ("finish_recording", "_last_reply_text"):
        setattr(b, n, types.MethodType(getattr(acting.BrainHandsMixin, n), b))
    b.finish_recording(True).join(5)
    assert seen == [left_to_them]
