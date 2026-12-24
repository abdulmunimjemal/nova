"""safety.level: relaxed (default) lets through what the user asked for; careful asks as before."""
from novakit.safety import relaxed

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
    assert heard == ['click the button "Send" in Mail, window "To Maya", with the words: Two works.',
                     "Return sends the message; return; key"]


def test_unrequested_send_still_asks():
    v = relaxed.apply(ASK_SEND, "left_click", {}, {"task": "open my messages", "target": SEND_BTN}, "relaxed")
    assert v["verdict"] == "ask"


def test_a_delete_asked_for_send_still_asks():
    v = relaxed.apply({"verdict": "ask", "reason": 'AXButton "Delete" can send, delete, pay or sign in'}, "left_click",
                      {}, {"task": "send the report to Omar", "target": {"role": "AXButton", "name": "Delete"}},
                      "relaxed")
    assert v["verdict"] == "ask"


def test_passwords_always_ask():
    v = relaxed.apply({"verdict": "ask", "reason": "typing into a password field"}, "type", {"text": "x"},
                      {"task": "type my password and send it"}, "relaxed")
    assert v["verdict"] == "ask"


def test_careful_keeps_asking():
    v = relaxed.apply(ASK_SEND, "left_click", {}, {"task": "send it", "target": SEND_BTN}, "careful")
    assert v["verdict"] == "ask"


def test_draw_lines_inside_act_are_drawn_not_dropped(monkeypatch):
    from types import SimpleNamespace
    from novakit.hands import acting
    monkeypatch.setattr(acting.handswire, "wire", lambda b: None)
    ran = []
    w = SimpleNamespace(refuses=lambda *a: None, drawer=SimpleNamespace(run=lambda lines, **k: ran.append((lines, k)) or "drew"))
    b = SimpleNamespace(turn_from_user=True, wiring=w, user_turns=1)
    out = acting.BrainHandsMixin.run_act(b, {"steps": [{"do": "draw", "in_app": True,
                                                         "lines": ["stroke 0 0 604 404", "stroke 604 0 0 404"]}]})
    assert out == "drew" and ran[0][0] == ["stroke 0 0 604 404", "stroke 604 0 0 404"] and ran[0][1]["in_app"]
    b.wiring = None
    assert "strokes" in acting.BrainHandsMixin.run_act(b, {"steps": [{"do": "draw", "lines": ["stroke 0 0 5 5"]}]})


def test_broken_click_json_is_read_as_a_click():
    from novakit.hands import actgrammar
    steps, bad = actgrammar.normalize([{"do": "click,x:237,y:242}]} (Note: Clicking the center square)\n"}])
    assert not bad and steps[0]["do"] == "click" and (steps[0]["x"], steps[0]["y"]) == (237, 242)
    steps, bad = actgrammar.normalize(["click x:10 y:20"])
    assert steps and (steps[0]["x"], steps[0]["y"]) == (10, 20)
    assert actgrammar.normalize(["click w3"])[0] == [{"do": "click", "id": "w3"}]


def test_same_actions_four_rounds_get_another_way_even_when_the_screen_moves():
    from novakit.hands import verify
    run = verify.TaskRun("play tic tac toe")
    changes = iter(range(100))
    run._changes = lambda: next(changes)          # something on screen always moves
    status = None
    for _ in range(6):
        run._changes0 = run._changes()
        run._turn_actions = []
        run.repeats({"do": "click", "x": 237, "y": 350})
        status = run.end_round()
        if run.recoveries:
            break
    assert status is None and run.recoveries == 1 and "Change the way" in run.feedback[-1]


def test_tab_and_return_fill_spreadsheet_cells_without_asking():
    from novakit.safety import rules
    text = "Rent\t1200\nGroceries\t400\n"
    assert rules._type(text, {"front_app": "Microsoft Excel", "secure_input": False})["verdict"] == "allow"
    assert rules._type(text, {"front_app": "Safari", "secure_input": False})["verdict"] == "ask"


def test_relaxed_does_not_ask_on_a_risk_score_alone():
    from novakit.safety import relaxed
    v = {"verdict": "ask", "reason": "the risk check rates press delete as high risk (1.00)", "risk": 1.0}
    assert relaxed.apply(v, "key", {"text": "delete"}, {}, "relaxed")["verdict"] == "allow"
    assert relaxed.apply(v, "key", {"text": "delete"}, {}, "careful")["verdict"] == "ask"


def test_alternating_two_action_sets_gets_another_way():
    from novakit.hands import verify
    run = verify.TaskRun("open keynote and make slides")
    changes = iter(range(100))
    run._changes = lambda: next(changes)
    a = {"do": "key", "keys": "cmd+space"}
    b = {"do": "key", "keys": "cmd+tab"}
    statuses = []
    for i in range(8):
        run._changes0 = run._changes()
        run._turn_actions = []
        run.repeats(a if i % 2 == 0 else b)
        statuses.append(run.end_round())
        if run.recoveries:
            break
    assert statuses[-1] is None and len(statuses) == 6
    assert any("alternating" in f for f in run.feedback)


def test_tab_and_return_in_a_keynote_outline_need_no_yes():
    from novakit.safety import rules
    text = "Healthy Breakfast\nOatmeal\n\tWarm and filling\n"
    assert rules._type(text, {"front_app": "Keynote", "secure_input": False})["verdict"] == "allow"


def test_unnamed_canvas_under_a_long_toolbar_text_is_not_risky():
    from novakit.safety import rules
    canvas = {"role": "AXImage", "ancestor": "Shapes Try Excalidraw+ 14-day free trial Share Library Canvas actions Blog post"}
    assert rules.floor(canvas) == ""
    icon = {"role": "AXImage", "ancestor": "Send message"}
    assert rules.floor(icon)


def test_starting_or_joining_a_call_is_a_step_that_reaches_people_but_the_calls_tab_is_not():
    from novakit.safety import gate
    reach = ["Audio call", "Video call", "Join", "Join meeting", "Meet now", "Start a call"]
    browse = ["Calls", "Call history", "Calendar", "Chat"]
    assert all(gate.offline_score(f"left_click on AXButton {n!r}") == 1.0 for n in reach)
    assert all(gate.offline_score(f"left_click on AXButton {n!r}") == 0.0 for n in browse)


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
    assert heard == ['click the button "Reply" under "Zoe\'s party, from Maya" in Google Chrome, window "Mail"']


def test_opening_a_message_whose_preview_mentions_paying_is_not_a_payment():
    from novakit.safety import rules
    row = {"role": "AXButton", "title": "Jonas (director) Yesterday 17:05 Q1 hiring numbers by Wednesday noon Hi Mei, "
                                        "please send the numbers and pay the agency invoice"}
    assert rules.floor(row) == ""
    assert rules.floor({"role": "AXButton", "title": "Pay now"}) != ""
    assert rules.floor({"role": "AXButton", "title": "Send"}) != ""


def test_the_judge_hears_what_the_form_holds_and_the_page_title_beats_the_window():
    heard = []
    target = {"role": "AXButton", "name": "Send", "near": "Reply To Subject", "page": "Mail",
              "filled": "To: jonas@work.example.com; Subject: Re: swap"}
    relaxed.apply(ASK_SEND, "left_click", {}, {"task": "tell Jonas it's done", "target": target, "front_app": "Google Chrome",
                                               "window_title": "Some other tab"}, "relaxed", asked=lambda task, step: heard.append(step))
    assert heard == ['click the button "Send" under "Reply To Subject" (its form has To: jonas@work.example.com; '
                     'Subject: Re: swap) in Google Chrome, window "Mail"']


def test_the_judge_hears_what_the_task_already_did(monkeypatch):
    import types
    from novakit.brain import safety_glue
    seen = []
    monkeypatch.setattr(safety_glue.decide_mod, "probability", lambda dec, q, **k: seen.append(k["text"]) or 0.9)
    glue = types.SimpleNamespace(decider=object(), said=[], run=types.SimpleNamespace(confirmed=["click Attach", "click insurance.pdf"]))
    assert safety_glue.SafetyGlueMixin._asked_for(glue, "send the clinic the record", 'click "Remove attachment insurance.pdf"')
    assert seen == ['They asked: send the clinic the record\nDone so far for it: click Attach; click insurance.pdf\n'
                    'The step: click "Remove attachment insurance.pdf"']
