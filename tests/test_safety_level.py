"""safety.level: relaxed (default) lets through what the user asked for; careful asks as before."""
from novakit.safety import relaxed
from novakit.core.types import Origin, Turn

ASK_SEND = {"verdict": "ask", "reason": 'AXButton "Send" can send, delete, pay or sign in'}
SEND_BTN = {"role": "AXButton", "name": "Send"}


def test_asked_to_send_presses_send():
    v = relaxed.apply(ASK_SEND, "left_click", {}, {"task": "Send Omar a message saying I'll be late", "target": SEND_BTN},
                      "relaxed", asked=lambda *_: True)
    assert v["verdict"] == "allow"


def test_return_in_a_message_box_when_asked_to_reply():
    v = relaxed.apply({"verdict": "ask", "reason": "Return sends the message"}, "type", {"text": "ok", "submit": True},
                      {"task": "reply to Sara that it works"}, "relaxed", asked=lambda *_: True)
    assert v["verdict"] == "allow"


def test_the_judge_hears_the_step_in_plain_words():
    heard = []
    relaxed.apply(ASK_SEND, "left_click", {}, {"task": "write Maya back", "target": SEND_BTN, "front_app": "Mail",
                                                  "window_title": "To Maya", "last_typed": "Two works."},
                  "relaxed", asked=lambda task, step: heard.append(step))
    relaxed.apply({"verdict": "ask", "reason": "Return sends the message"}, "key", {"key": "return"}, {"task": "x"}, "relaxed",
                  asked=lambda task, step: heard.append(step))
    first, second = heard                    # the control, the app, the window and the typed words; a key by its reason
    assert all(w in first for w in ('"Send"', "Mail", "To Maya", "Two works."))
    assert "Return sends the message" in second


def test_unrequested_send_still_asks():
    v = relaxed.apply(ASK_SEND, "left_click", {}, {"task": "open my messages", "target": SEND_BTN}, "relaxed")
    assert v["verdict"] == "ask"


def test_a_delete_asked_for_send_still_asks():
    v = relaxed.apply({"verdict": "ask", "reason": 'AXButton "Delete" can send, delete, pay or sign in'}, "left_click",
                      {}, {"task": "send the report to Omar", "target": {"role": "AXButton", "name": "Delete"}},
                      "relaxed")
    assert v["verdict"] == "ask"


def test_credentials_always_ask_whatever_was_asked():
    """Read from structure: the judge marked the verdict, or the field the step lands on is secure."""
    ask = {"verdict": "ask", "reason": "a step"}
    task = {"task": "type my code and send it"}
    for v, ctx in [({**ask, "credential": True}, task), (ask, {**task, "focused": {"role": "AXSecureTextField"}}),
                   (ask, {**task, "target": {"role": "AXTextField", "secure": True}}), (ask, {**task, "secure_input": True})]:
        assert relaxed.apply(v, "type", {"text": "x"}, ctx, "relaxed", asked=lambda *_: True)["verdict"] == "ask"
    assert relaxed.apply(ask, "type", {"text": "x"}, task, "relaxed", asked=lambda *_: True)["verdict"] == "allow"


def test_careful_keeps_asking():
    v = relaxed.apply(ASK_SEND, "left_click", {}, {"task": "send it", "target": SEND_BTN}, "careful")
    assert v["verdict"] == "ask"


def test_draw_lines_inside_act_are_drawn_not_dropped(monkeypatch):
    from types import SimpleNamespace
    from novakit.hands import acting
    monkeypatch.setattr(acting.handswire, "wire", lambda b: None)
    ran = []
    w = SimpleNamespace(refuses=lambda *a: None, drawer=SimpleNamespace(run=lambda lines, **k: ran.append((lines, k)) or "drew"))
    b = SimpleNamespace(turn=Turn(Origin.VOICE), wiring=w, user_turns=1)
    out = acting.BrainHandsMixin.run_act(b, {"steps": [{"do": "draw", "in_app": True,
                                                         "lines": ["stroke 0 0 604 404", "stroke 604 0 0 404"]}]})
    assert out.status == "drawn" and str(out) == "drew" and ran[0][0] == ["stroke 0 0 604 404", "stroke 604 0 0 404"] and ran[0][1]["in_app"]
    b.wiring = None
    out = acting.BrainHandsMixin.run_act(b, {"steps": [{"do": "draw", "lines": ["stroke 0 0 5 5"]}]})
    assert out.status == "not_run" and "strokes" in str(out)


def test_broken_click_json_is_read_as_a_click():
    from novakit.hands import actgrammar
    steps, bad = actgrammar.normalize([{"do": "click,x:237,y:242}]} (Note: Clicking the center square)\n"}])
    assert not bad and steps[0]["do"] == "click" and (steps[0]["x"], steps[0]["y"]) == (237, 242)
    steps, bad = actgrammar.normalize(["click x:10 y:20"])
    assert steps and (steps[0]["x"], steps[0]["y"]) == (10, 20)
    assert actgrammar.normalize(["click w3"])[0] == [{"do": "click", "id": "w3"}]


def test_tab_and_return_fill_spreadsheet_cells_without_asking():
    from novakit.safety import rules
    text = "Rent\t1200\nGroceries\t400\n"
    assert rules.check_action("type", {"text": text}, {"front_app": "Gridly", "secure_input": False,
                                                            "app_declared": {"doc_roles": ["Editor", "Viewer"]}})["verdict"] == "allow"
    assert rules.check_action("type", {"text": text}, {"front_app": "Surfer", "secure_input": False,
                                                          "app_declared": {"schemes": ["http", "https"], "doc_roles": ["Editor"]}})["verdict"] == "ask"


def test_tab_and_return_in_a_keynote_outline_need_no_yes():
    from novakit.safety import rules
    text = "Healthy Breakfast\nOatmeal\n\tWarm and filling\n"
    assert rules.check_action("type", {"text": text}, {"front_app": "Slidez", "secure_input": False,
                                                            "app_declared": {"doc_roles": ["Editor"]}})["verdict"] == "allow"


def test_closing_an_app_goes_ahead_the_app_asks_itself_if_something_would_be_lost():
    from novakit.safety import gate
    quit_ask = gate.instant_actions("quit_app", "Pages")
    for lvl in ("relaxed", "off"):
        assert relaxed.apply(quit_ask, "quit_app", {}, {"task": "open my notes"}, lvl)["verdict"] == "allow"
    assert relaxed.apply(quit_ask, "quit_app", {}, {"task": "open my notes"}, "careful")["verdict"] == "ask"


def test_the_judge_hears_what_a_web_control_belongs_to_and_on_which_page():
    heard = []
    target = {"role": "AXButton", "name": "Reply", "near": "Zoe's party, from Maya", "page": "Mail"}
    relaxed.apply(ASK_SEND, "left_click", {}, {"task": "tell Maya we can come", "target": target, "front_app": "Google Chrome"},
                  "relaxed", asked=lambda task, step: heard.append(step))
    assert "Reply" in heard[0] and "Zoe's party, from Maya" in heard[0] and 'window "Mail"' in heard[0]


def test_the_judge_hears_what_the_form_holds_and_the_page_title_beats_the_window():
    heard = []
    target = {"role": "AXButton", "name": "Send", "near": "Reply To Subject", "page": "Mail",
              "filled": "To: jonas@work.example.com; Subject: Re: swap"}
    relaxed.apply(ASK_SEND, "left_click", {}, {"task": "tell Jonas it's done", "target": target, "front_app": "Google Chrome",
                                               "window_title": "Some other tab"}, "relaxed", asked=lambda task, step: heard.append(step))
    assert "jonas@work.example.com" in heard[0] and 'window "Mail"' in heard[0] and "Some other tab" not in heard[0]


def test_the_judge_hears_what_the_task_already_did(monkeypatch):
    """Undoing the task's own slip is part of the task: the judge is told the steps already done for it."""
    import types
    from novakit.brain import safety_glue
    seen = []
    monkeypatch.setattr(safety_glue.decide_mod, "probability", lambda dec, q, **k: seen.append(k["text"]) or 0.9)

    class Glue(safety_glue.SafetyGlueMixin):
        decider, said = object(), []
        run = types.SimpleNamespace(confirmed=["click Attach", "click insurance.pdf"])

    assert Glue()._asked_for("send the clinic the record", 'click "Remove attachment insurance.pdf"')
    assert len(seen) == 1
    for part in ("send the clinic the record", "click Attach; click insurance.pdf", "Remove attachment insurance.pdf"):
        assert part in seen[0]
