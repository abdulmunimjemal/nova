"""The relaxed level's safety check (novakit/safety/judged.py): a step's shape says whether it is judged, the judge
model decides, words never do. Fakes only: no model is called and nothing is pressed."""
from novakit.safety import judged


def judge_of(answers, calls=None):
    def judge(step):
        if calls is not None:
            calls.append(step)
        return answers
    return judge


BUTTON = {"target": {"role": "AXButton", "title": "Continue"}, "front_app": "Shop", "task": "find me a lamp"}


def test_only_steps_that_can_do_something_by_themselves_are_judged():
    calls = []
    j = judge_of({"consequential": 0.0, "asked": 0.0, "credential": 0.0}, calls)
    field = {"target": {"role": "AXTextField", "title": "Search"}, "focused": {"role": "AXTextField"}}
    for name, inp, ctx in [("type", {"text": "lamps"}, field), ("left_click", {}, field), ("scroll", {}, {}),
                           ("left_click", {"coordinate": [5, 5]}, {}), ("key", {"text": "down"}, {})]:
        assert judged.verdict(j, name, inp, ctx)[0]["verdict"] == "allow"
    assert calls == []
    for name, inp, ctx in [("left_click", {}, BUTTON), ("key", {"text": "return"}, field),
                           ("type", {"text": "lamps\n"}, field), ("shell", {"text": "ls"}, {})]:
        judged.verdict(j, name, inp, ctx)
    assert len(calls) == 4


def test_the_judge_decides_not_the_words_on_the_button():
    send = {**BUTTON, "target": {"role": "AXButton", "title": "Send"}}
    v, lasting = judged.verdict(judge_of({"consequential": 0.1, "asked": 0.0, "credential": 0.0}), "left_click", {}, send)
    assert v["verdict"] == "allow" and not lasting               # "Send" that only sends a search: nothing lasting
    v, lasting = judged.verdict(judge_of({"consequential": 0.9, "asked": 0.1, "credential": 0.0}), "left_click", {}, BUTTON)
    assert v["verdict"] == "ask" and lasting and v["control"]    # "Continue" that pays, unasked: it asks


def test_what_they_asked_for_runs_and_credentials_always_ask():
    v, lasting = judged.verdict(judge_of({"consequential": 0.9, "asked": 0.9, "credential": 0.0}), "left_click", {}, BUTTON)
    assert v["verdict"] == "allow" and lasting                   # lasting: it waits until they finish speaking
    v, _ = judged.verdict(judge_of({"consequential": 0.9, "asked": 0.9, "credential": 0.8}), "left_click", {}, BUTTON)
    assert v["verdict"] == "ask"


def test_no_answer_asks_and_a_password_field_is_never_typed_into():
    assert judged.verdict(judge_of(None), "left_click", {}, BUTTON)[0]["verdict"] == "ask"
    assert judged.verdict(None, "left_click", {}, BUTTON)[0]["verdict"] == "ask"
    v, _ = judged.verdict(judge_of(None), "type", {"text": "x"}, {"focused": {"role": "AXSecureTextField"}})
    assert v["verdict"] == "block"


def test_the_judge_reads_the_step_as_a_person_would_say_it():
    calls = []
    ctx = {**BUTTON, "target": {"role": "AXButton", "title": "Place order", "near": "Basket: lamp, 39 dollars"}}
    judged.verdict(judge_of({"consequential": 0.9, "asked": 0.9, "credential": 0.0}, calls), "left_click", {}, ctx)
    assert 'the button "Place order"' in calls[0] and "Basket: lamp" in calls[0] and "Shop" in calls[0]


def test_a_control_the_whole_screen_check_cleared_needs_no_call_of_its_own():
    calls = []
    j = judge_of({"consequential": 0.9, "asked": 0.0, "credential": 0.0}, calls)
    v, lasting = judged.verdict(j, "left_click", {}, BUTTON, settled=lambda ctx: True)
    assert v["verdict"] == "allow" and not lasting and calls == []
    assert judged.verdict(j, "left_click", {}, BUTTON, settled=lambda ctx: False)[0]["verdict"] == "ask"
    v, _ = judged.verdict(j, "key", {"text": "return"}, {"focused": {"role": "AXTextField"}}, settled=lambda ctx: True)
    assert v["verdict"] == "ask" and len(calls) == 2        # only presses of a listed control are cleared that way


def test_the_screen_is_judged_once_while_the_model_reads_it():
    from novakit.brain.decide import decide as dq
    from test_safety_nova import brain
    b = brain()
    b.decider = dq.FakeDecider({"lasting_controls": ["w2"]})
    b.said = [(1, "order me a lamp", 0.0, False)]
    b._look_ahead("Chrome page: Shop | https://shop.example\nw1 button 'Catalog'\nw2 button 'Place order'\n"
                  "Page text (start):\nw9 is not a control")
    task = "order me a lamp"
    assert b._screen_settled({"task": task, "target": {"view_id": "w1", "title": "Catalog"}})
    assert not b._screen_settled({"task": task, "target": {"view_id": "w2", "title": "Place order"}})
    assert not b._screen_settled({"task": task, "target": {"view_id": "w1", "title": "Pay now"}})   # the page changed
    assert not b._screen_settled({"task": task, "target": {"view_id": "w9", "title": "is not a control"}})
    assert not b._screen_settled({"task": "something else", "target": {"view_id": "w1", "title": "Catalog"}})
    assert len(b.decider.calls) == 1
    b.decider = dq.FakeDecider({})                          # no answer: nothing is cleared
    b._look_ahead("Chrome page: Shop\nw1 button 'Catalog'")
    assert not b._screen_settled({"task": task, "target": {"view_id": "w1", "title": "Catalog"}})


def test_a_screen_read_again_is_not_judged_again_and_every_verdict_stays_the_same():
    """The view after a step and a fresh read of the same view used to start a second and third judgment of the same
    screen. Judged once now: the verdicts of every press are what a fresh judgment each time gives."""
    from novakit.brain.decide import decide as dq
    from test_safety_nova import brain
    shop = ("Chrome page: Shop | https://shop.example\nw1 button 'Catalog'\nw2 button 'Place order'\n"
            "Page text (start):\nlamps")
    cart = "Chrome page: Cart | https://shop.example/cart\nw1 button 'Pay now'\nw3 link 'Back'"
    lasting = {shop: ["w2"], cart: ["w1"]}
    reads = [shop, shop, shop, cart, cart, shop]            # the screens as the task read them, repeats included
    presses = [("w1", "Catalog"), ("w2", "Place order"), ("w1", "Pay now"), ("w3", "Back")]

    def run(remember: bool):
        b = brain()
        b.decider = dq.FakeDecider({"lasting_controls": lambda q, text: next(v for k, v in lasting.items()
                                                                             if k in text)})
        b.said = [(1, "order me a lamp", 0.0, False)]
        out = []
        for view in reads:
            if not remember:
                b._screens_judged = {}                      # as before: every read is judged afresh
            b._look_ahead(view)
            out.append([b._screen_settled({"task": "order me a lamp", "target": {"view_id": i, "title": t}})
                        for i, t in presses])
        b._screen_judged["done"].wait(2)
        return out, len(b.decider.calls)

    once, n_once = run(True)
    afresh, n_afresh = run(False)
    assert once == afresh                                   # identical verdicts on the same inputs
    assert n_afresh == len(reads) and n_once == 2           # one judgment per screen, not one per read


def test_a_new_screen_a_new_request_or_a_screen_with_no_answer_is_judged_again():
    from novakit.brain.decide import decide as dq
    from test_safety_nova import brain
    b = brain()
    answers = iter([None, ["w2"], ["w2"], ["w2"]])
    b.decider = dq.FakeDecider({"lasting_controls": lambda q, text: next(answers)})
    b.said = [(1, "order me a lamp", 0.0, False)]
    view = "Chrome page: Shop\nw1 button 'Catalog'\nw2 button 'Place order'"
    b._look_ahead(view)                                     # no answer: nothing cleared, and asked again next time
    assert not b._screen_settled({"task": "order me a lamp", "target": {"view_id": "w1", "title": "Catalog"}})
    b._look_ahead(view)
    assert b._screen_settled({"task": "order me a lamp", "target": {"view_id": "w1", "title": "Catalog"}})
    b._look_ahead(view + "\nw4 button 'Gift wrap'")         # the screen changed
    b.said = [(2, "order me a desk", 0.0, False)]
    b._look_ahead(view)                                     # another request
    b._screen_judged["done"].wait(2)                        # judged in the background
    assert len(b.decider.calls) == 4
