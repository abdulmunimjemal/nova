"""Nova's wiring of the safety gate: _safety fails closed, one spoken yes per act step, a stop drops it,
open_url and Chrome open only safe targets, Spotlight never opens programs. Fakes only: nothing is opened,
clicked or typed, and no model is called."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.hands import act_result
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.core.types import Origin, Turn
from novakit.hands import chrome as nova_chrome  # noqa: E402
from novakit.brain import safety_glue as nova_safety_glue  # noqa: E402
from novakit.safety import loaded as safety_loaded  # noqa: E402
from novakit.hands import computer as nova_computer  # noqa: E402
from novakit.hands import displays as nova_displays  # noqa: E402
from novakit.app import runtime as nova_runtime  # noqa: E402
from novakit.hands import spotlight as nova_spotlight  # noqa: E402
import subprocess  # noqa: E402
from novakit.safety import approvals as safety_approvals
from novakit.safety import gate as safety_gate
from novakit.safety import remembered as safety_remembered
from novakit.safety import judged as safety_judged
from novakit.brain.decide import decide as dq


class FakeSettings:
    def __init__(self, **safety_over):
        self.data = {"safety": {"risk_check": "offline", **safety_over}, "background_model": "m"}

    def get(self):
        return self.data

    snapshot = get


class FakeOverlay:
    def state(self, *a):
        pass


class FakeFast:
    """Runs steps like FastHands' gate does: a step that asks raises NeedsApproval unless approved."""

    def __init__(self, ask_on):
        self.ask_on, self.ran = ask_on, []
        self.screen = self.on_kill = self.on_escape = None

    def configure(self, cfg):
        pass

    def start_watch(self, enabled=True):
        return None

    def act(self, steps, app=""):
        for s in steps:
            if s.get("id") == self.ask_on and not s.get("approved"):
                e = nova_computer.NeedsApproval("Send can send")
                e.step = dict(s)
                raise e
            self.ran.append(s.get("id"))
        return act_result.ActResult("done", "ok", act_result.DONE, "VIEW")


def _step(text):
    return text.rsplit("The step: ", 1)[-1]


# A stand-in for the judge model (novakit/safety/judged.py): what a step in these tests does, as the model would
# read it, and nothing their request asked for. Tests only: the product has no such list.
LASTING = ("Submit", "Send", "Pay", "Delete", "Sign in", "Post", "Enviar", "Empty", "OK", "press Return", "rm ")
JUDGE = {"consequential": lambda q, t: 0.9 if any(w in _step(t) for w in LASTING) else 0.1,
         "asked_for": 0.0,
         "credential": lambda q, t: 0.9 if "password" in _step(t).lower() else 0.0,
         # the same form every time: a timesheet's own button, nothing that pays, signs in or reaches someone
         "repeatable": lambda q, t: 0.9 if "timesheet" in _step(t).lower() and not any(
             w in _step(t) for w in ("Checkout", "Payment", "security", "Transfer", "password")) else 0.0}


def brain(fast=None, **safety_over):
    b = object.__new__(nova_brain.Brain)
    b.decider = dq.FakeDecider(dict(JUDGE))
    b.settings = FakeSettings(**safety_over)
    b.approvals = safety_approvals.Approvals()
    b.said, b.held, b._yes_once, b._scorer = [], set(), False, None
    b.user_turns, b.turn = 0, Turn(Origin.VOICE)
    b.frames, b.keys, b.args = None, None, None
    b.overlay, b.guide, b.rec, b.last_view, b.rec_failed = FakeOverlay(), None, None, "", False
    b.fast = fast
    b.nova = None
    return b


# ------------------------------------------------------------------ fail closed
def test_safety_fails_closed(monkeypatch):
    b = brain()
    monkeypatch.setattr(safety_judged, "verdict", lambda *a, **k: 1 / 0)
    assert b._safety("left_click", {}, {})["verdict"] == "ask"
    monkeypatch.setattr(safety_judged, "verdict", lambda *a, **k: ({"reason": "no verdict"}, False))
    assert b._safety("left_click", {}, {})["verdict"] == "ask"
    b2 = brain()
    b2.decider = dq.FakeDecider({})                                           # the judge gives no answer: it asks
    assert b2._safety("left_click", {}, {"target": {"role": "AXButton", "title": "Go"}})["verdict"] == "ask"
    monkeypatch.setattr(safety_loaded, "ok", False)
    assert b._safety("left_click", {}, {})["verdict"] == "ask"


def test_a_yes_covers_one_ask_and_never_a_block():
    b = brain()
    send = {"front_app": "Mail", "focused": {}, "secure_input": False, "target": {"role": "AXButton", "title": "Send"}}
    b._yes_once = True
    assert b._safety("left_click", {}, send)["verdict"] == "allow"
    assert b._safety("left_click", {}, send)["verdict"] == "ask"          # used up
    b._yes_once = True
    assert b._safety("type", {"text": "x"}, {"secure_input": False,
                                             "focused": {"role": "AXSecureTextField"}})["verdict"] == "block"


def test_stale_frame_blocks_pixel_clicks(monkeypatch):
    b = brain(raw_coordinates_strict=False)
    b.frames = type("F", (), {"stale": lambda self, pts: "the screen around (5, 5) changed since the last look"})()
    v = b._safety("left_click", {"coordinate": [5, 5]}, {"secure_input": False})
    assert v["verdict"] == "block" and "changed" in v["reason"]


def test_raw_coordinates_are_checked_against_found_elements_when_careful(monkeypatch):
    b = brain(stale_frame_check=False, level="careful")
    monkeypatch.setattr(b, "_known_targets", lambda target=None: [{"x": 100, "y": 100, "w": 40, "h": 20}],
                        raising=False)
    assert b._safety("left_click", {"coordinate": [110, 110]}, {"secure_input": False})["verdict"] == "allow"
    assert b._safety("left_click", {"coordinate": [600, 600]}, {"secure_input": False})["verdict"] == "block"


def test_relaxed_lets_clicks_land_anywhere_on_a_board(monkeypatch):
    b = brain(stale_frame_check=False)          # the default level: games and canvases click by position
    monkeypatch.setattr(b, "_known_targets", lambda target=None: [{"x": 100, "y": 100, "w": 40, "h": 20}],
                        raising=False)
    assert b._safety("left_click", {"coordinate": [600, 600]}, {"secure_input": False})["verdict"] == "allow"


# ------------------------------------------------------------------ one spoken yes per act step
STEPS = [{"do": "click", "id": "e1"}, {"do": "click", "id": "e2", "label": "Send"}, {"do": "click", "id": "e3"}]


def fresh_steps():
    return [dict(s) for s in STEPS]


def test_act_asks_once_per_step_and_a_clear_yes_approves_only_that_step():
    f = FakeFast(ask_on="e2")
    b = brain(f)
    b.note_user_turn("send Sara the file")
    out = b.run_act({"steps": fresh_steps()})
    assert out.status == "needs_yes" and '"id": "e2"' in str(out) and f.ran == ["e1"]
    # the model may not approve itself
    out = b.run_act({"steps": [{"do": "click", "id": "e2", "approved": True}]})
    assert out.status == "needs_yes"
    b.note_user_turn("yes, go ahead", True)
    out = b.run_act({"steps": fresh_steps()[1:]})
    assert out.ok and f.ran == ["e1", "e2", "e3"]
    # used up: the same step asks again
    assert b.run_act({"steps": fresh_steps()[1:2]}).status == "needs_yes"


def test_no_yes_or_a_late_yes_or_a_stop_approves_nothing():
    f = FakeFast(ask_on="e2")
    b = brain(f)
    b.note_user_turn("send it")
    b.run_act({"steps": fresh_steps()[1:2]})
    b.note_user_turn("hmm, wait")
    assert b.run_act({"steps": fresh_steps()[1:2]}).status == "needs_yes"
    # expired: more than a minute between the question and the yes
    b.approvals.pending["at"] -= 61
    b.note_user_turn("yes", True)
    assert b.run_act({"steps": fresh_steps()[1:2]}).status == "needs_yes"
    # a stop drops it: the yes after it sends nothing
    b.drop_approval("stop")
    b.note_user_turn("yes", True)
    assert b.run_act({"steps": fresh_steps()[1:2]}).status == "needs_yes"
    assert "e2" not in f.ran


def test_a_turn_that_did_not_come_from_the_user_cannot_use_the_yes():
    f = FakeFast(ask_on="e2")
    b = brain(f)
    b.note_user_turn("send it")
    b.run_act({"steps": fresh_steps()[1:2]})
    b.note_user_turn("yes", True)
    b.turn = Turn(Origin.AGENT)
    assert b.run_tool("act", {"steps": fresh_steps()[1:2]}).startswith("Refused")


def test_signature_drawing_asks_before_anything_runs(monkeypatch):
    f = FakeFast(ask_on=None)
    b = brain(f)
    monkeypatch.setattr(b, "_describe_ids", lambda ids: {"w5": {"role": "AXGroup", "title": "Signature"}},
                        raising=False)
    b.note_user_turn("fill in the lease form")
    steps = [{"do": "click", "id": "e1"}, {"do": "draw", "id": "w5", "strokes": [[[0, 0], [1, 1]]]}]
    out = b.run_act({"steps": [dict(s) for s in steps]})
    assert out.status == "needs_yes" and "signs for the user" in str(out) and f.ran == []
    b.note_user_turn("yes, sign it", True)
    assert b.run_act({"steps": [dict(s) for s in steps]}).ok and f.ran == ["e1", "w5"]


def test_task_words_skip_a_bare_yes():
    b = brain()
    b.note_user_turn("send Bob the report")
    b.note_user_turn("yes", True)
    assert b.task_words() == "send Bob the report"


# ------------------------------------------------------------------ open targets in Nova's tools
@pytest.fixture
def opened(monkeypatch):
    """Every way Nova opens something is faked: nothing really opens on this Mac."""
    from novakit.hands import opener
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **k: calls.append(list(args)))
    monkeypatch.setattr(opener, "perform", lambda t, activate, timeout=5.0: calls.append(
        ["open", t.get("url") or t.get("path")]) or None)
    return calls


def test_open_url_checks_the_user_turn_first(opened):
    b = brain()
    b.turn = Turn(Origin.AGENT)
    assert b.run_tool("open_url", {"url": "x.com"}).startswith("Refused") and opened == []


def test_chrome_open_refuses_non_web_schemes(monkeypatch):
    ran = []
    monkeypatch.setattr(nova_chrome, "_osa", lambda *a, **k: ran.append(a) or (True, ""))
    monkeypatch.setitem(nova_displays.PREFERRED_DISPLAY, "d", None)
    assert nova_chrome.chrome("open", url="file:///etc/passwd").startswith("Could not open it") and ran == []
    assert nova_chrome.chrome("open", url="javascript:alert(1)").startswith("Could not open it") and ran == []
    assert nova_chrome.chrome("open", url="x.com") == "Opened https://x.com." and ran[-1][-1] == "https://x.com"


def test_spotlight_never_opens_a_program(monkeypatch):
    b = brain()
    opened = []
    monkeypatch.setattr(nova_spotlight, "find", lambda q, limit=8: [
        {"name": "run.command", "kind": "file", "path": "/Users/x/run.command"}])
    monkeypatch.setattr(nova_spotlight, "run", lambda q, do_open: opened.append(do_open) or "LIST")
    out = b.run_tool("spotlight", {"query": "run", "open": True})
    assert out.startswith("Not opened") and opened == [False]


def test_safety_settings_need_the_users_own_turn():
    b = brain()
    b.turn = Turn(Origin.AGENT)
    out = b.run_tool("update_settings", {"changes": [{"key": "safety.confirmations", "value": "off"}]})
    assert out.startswith("Refused")


# ------------------------------------------------------------------ fast hands' _check
@pytest.fixture
def hands(monkeypatch):
    from novakit.hands import apps
    from novakit.hands import axread
    from novakit.hands import fasthands
    monkeypatch.setattr(apps, "front_app", lambda: {"pid": 42, "name": "Google Chrome", "window_title": "x"})
    monkeypatch.setattr(axread, "focused_element", lambda pid=None: {})
    seen = []

    def gate(name, inp, ctx):
        seen.append((name, inp, ctx))
        return safety_gate.gate(name, inp, {**ctx, "secure_input": False})
    h = fasthands.FastHands(safety=gate)
    h.seen = seen
    return h


def test_check_passes_held_keys(hands):
    from types import SimpleNamespace
    hands._live_input = SimpleNamespace(held=SimpleNamespace(empty=False, names=["cmd"]))
    with pytest.raises(nova_computer.NeedsApproval):
        hands._check("type", {"do": "type", "text": "q"}, None)          # cmd+q
    assert hands.seen[-1][2]["held"] == {"cmd"}


def test_check_fails_closed(hands):
    hands.safety = lambda *a: 1 / 0
    with pytest.raises(nova_computer.NeedsApproval):
        hands._check("click", {"do": "click", "id": "e1"}, {"role": "AXButton", "title": "OK"})
    hands.safety = lambda *a: {}
    with pytest.raises(nova_computer.NeedsApproval):
        hands._check("click", {"do": "click", "id": "e1"}, {"role": "AXButton", "title": "OK"})
    hands._check("click", {"do": "click", "id": "e1", "approved": True}, {"role": "AXButton", "title": "OK"})


# ------------------------------------------------------------------ instant commands pass the gate
def test_instant_commands_are_gated_and_wait_for_a_yes():
    assert brain().gate_instant(("quit_app", "Slack", "quit Slack"), "quit Slack") is None   # relaxed: the user said it
    b = brain(level="careful")
    assert b.gate_instant(("key", "control+tab", "next tab"), "next tab") is None
    said = b.gate_instant(("quit_app", "Slack", "quit Slack"), "quit Slack")
    assert said.endswith("Shall I go ahead?") and b.approvals.pending["key"].startswith("instant:")
    n = object.__new__(nova_runtime.Nova)
    n.brain = b
    assert n.instant_yes(True) == ("quit_app", "Slack", "quit Slack")
    assert b.approvals.pending is None
    b.gate_instant(("quit_app", "Slack", "quit Slack"), "quit Slack")
    assert n.instant_yes(False) is None and b.approvals.pending is None   # anything else: no
    b.gate_instant(("quit_app", "Slack", "quit Slack"), "quit Slack")
    b.approvals.pending["at"] -= 61
    assert n.instant_yes(True) is None                                                # too late


def test_instant_quit_said_out_loud_runs_with_confirmations_off():
    b = brain(confirmations=False)
    assert b.gate_instant(("quit_app", "Slack", "quit Slack"), "quit Slack") is None   # asked for: it quits
    assert b.gate_instant(("key", "cmd+return", "pressed cmd+return"), "press cmd return") is None


# ------------------------------------------------------------------ a yes is remembered (safety.remember_yes)
SUBMIT = {"role": "AXButton", "title": "Submit timesheet"}


class GatedHands(FakeFast):
    """One click per step on self.target, through the brain's own gate, as FastHands does it."""

    def __init__(self):
        super().__init__(None)
        self.target, self.app, self.title, self.declared = SUBMIT, "Hours", "Week 12", {}

    def act(self, steps, app=""):
        for s in steps:
            ctx = {"front_app": self.app, "window_title": self.title, "focused": {}, "target": self.target,
                   "app_declared": self.declared}
            v = self.gate("left_click", {}, ctx)
            if v["verdict"] == "block":
                raise nova_computer.ActionError(v["reason"])
            if v["verdict"] == "ask" and not s.get("approved"):
                e = nova_computer.NeedsApproval(v["reason"])
                e.step = dict(s)
                raise e
            self.ran.append(self.target["title"])
        return act_result.ActResult("done", "ok", act_result.DONE)


def remembering(tmp_path, **safety_over):
    f = GatedHands()
    b = brain(f, **safety_over)
    b.settings.yeses = safety_remembered.Yeses(tmp_path / "yeses.json")
    f.gate = b._safety
    return b, f


def click(b, words="finish the weekly routine"):
    b.note_user_turn(words, words in ("yes", "yes, go ahead"))           # as the model on this Mac hears it
    return b.run_act({"steps": [{"do": "click", "id": "e1"}]})


def asks_then(b, answer):
    """Nova asks about the click, the user answers, the model tries again. True when it then ran."""
    assert click(b).status == "needs_yes"
    return click(b, answer).ok


def test_one_yes_to_a_routine_step_is_enough(tmp_path, capsys):
    b, f = remembering(tmp_path)
    assert asks_then(b, "yes, go ahead")
    assert click(b).ok and f.ran == ["Submit timesheet"] * 2
    assert 'they said yes before: press "Submit timesheet" in Hours' in capsys.readouterr().out
    [y] = b.settings.yeses.all()
    assert y["uses"] >= 1 and y["last_used"] and set(y) <= {*safety_remembered.FACTS, "uses", "last_used"}
    b2, _ = remembering(tmp_path)                                # after a restart
    assert click(b2).ok
    for other in ({"app": "Forms"}, {"target": {"role": "AXButton", "title": "Submit expenses"}}):
        b3, f3 = remembering(tmp_path)
        vars(f3).update(other)
        assert click(b3).status == "needs_yes"        # another app, another button: its own question


@pytest.mark.parametrize("answer", ["no", "hmm, wait", "yes but change the hours first"])
def test_anything_but_a_clear_yes_is_not_remembered(tmp_path, answer):
    b, f = remembering(tmp_path)
    assert not asks_then(b, answer) and b.settings.yeses.all() == [] and f.ran == []


def test_the_model_cannot_teach_a_yes(tmp_path):
    b, f = remembering(tmp_path)
    b.note_user_turn("finish the weekly routine")
    for _ in range(3):
        b.run_act({"steps": [{"do": "click", "id": "e1", "approved": True}]})
    b.turn = Turn(Origin.AGENT)
    b.run_act({"steps": [{"do": "click", "id": "e1"}]})
    assert f.ran == [] and b.settings.yeses.all() == []


@pytest.mark.parametrize("how", [
    {"target": {"role": "AXButton", "title": "Pay now"}},
    {"target": {"role": "AXButton", "title": "Submit payment"}},
    {"target": {"role": "AXButton", "title": "Submit order"}},
    {"target": {"role": "AXButton", "title": "Submit", "dialog": "Transfer 500 to Sam?"}},
    {"title": "Checkout"}, {"title": "Account security"},
    {"target": {"role": "AXButton", "title": "Sign in"}},
    {"target": {"role": "AXButton", "title": "Submit new password"}},
    {"target": {"role": "AXButton", "title": "Empty Trash"}},
    {"target": {"role": "AXButton", "title": "Delete permanently"}},
    {"target": {"role": "AXButton", "title": "OK", "dialog": "Delete 3 files?"}},
    {"target": {"role": "AXButton", "title": "Enviar"}},
    {"target": {"role": "AXButton", "title": "Send"}},              # to whom? the gate cannot see it
    {"target": {"role": "AXButton", "title": "Post"}},
])
def test_what_always_asks_still_asks_after_a_yes(tmp_path, how):
    b, f = remembering(tmp_path)
    vars(f).update(how)
    assert asks_then(b, "yes")                                   # the yes covers that one step
    assert click(b).status == "needs_yes" and b.settings.yeses.all() == []


def test_a_password_being_filled_in_is_never_a_routine(tmp_path, monkeypatch):
    from novakit.safety import rules
    b, f = remembering(tmp_path)
    assert asks_then(b, "yes") and click(b).ok
    monkeypatch.setattr(rules, "secure_input_on", lambda: True)
    assert click(b).status == "needs_yes"


def test_a_new_recipient_still_asks(tmp_path):
    b, f = remembering(tmp_path)
    f.app, f.target, f.title = "Messages", {"role": "AXButton", "title": "Send"}, "Sam"
    assert asks_then(b, "yes")
    f.title = "Someone new"
    assert click(b).status == "needs_yes"
    v = b._safety("key", {"text": "Return"}, {"front_app": "Messages", "window_title": "Sam",
                                              "focused": {"role": "AXTextArea", "title": "Message"}})
    assert v["verdict"] == "ask"


def test_a_block_stays_a_block(tmp_path, monkeypatch):
    b, f = remembering(tmp_path)
    assert asks_then(b, "yes") and click(b).ok
    monkeypatch.setattr(safety_judged, "verdict", lambda *a, **k: ({"verdict": "block", "reason": "no", "control": True}, False))
    out = click(b)
    assert not out.ok and str(out) == "no"
    assert safety_remembered.step_for("left_click", {}, {"front_app": "Hours", "target": SUBMIT},
                                      {"verdict": "block", "control": True}) is None


def test_web_steps_are_remembered_by_host(tmp_path, monkeypatch):
    b, f = remembering(tmp_path)
    f.app, page = "Google Chrome", ["https://www.hours.example/w/12?id=9", "Week 12"]
    f.declared = {"schemes": ["http", "https"]}                  # the browser handles web links
    monkeypatch.setattr(nova_safety_glue, "chrome_page", lambda: tuple(page))
    assert asks_then(b, "yes") and click(b).ok
    assert b.settings.yeses.all()[0]["place"] == "hours.example"
    page[0] = "https://other.example/"
    assert click(b).status == "needs_yes"             # another site
    page[:] = ["https://hours.example/", "Payment"]
    f.title = "Payment"                               # the window is the page: the judge reads it again each time
    assert click(b).status == "needs_yes"             # the same site, now paying
    monkeypatch.setattr(nova_safety_glue, "chrome_page", lambda: ())
    assert click(b).status == "needs_yes"             # a private window


def test_the_careful_level_asks_every_time(tmp_path):
    b, _ = remembering(tmp_path, level="careful")
    n = object.__new__(nova_runtime.Nova)
    n.brain = b
    quit_slack = ("quit_app", "Slack", "quit Slack")
    for _ in range(2):
        assert b.gate_instant(quit_slack, "quit Slack") and n.instant_yes(True) == quit_slack


def test_a_no_or_asking_again_forgets_it(tmp_path):
    b, f = remembering(tmp_path)
    assert asks_then(b, "yes")
    b.settings.data["safety"]["remember_yes"] = False            # off: asks again, and a no takes the yes back
    assert not asks_then(b, "no") and b.settings.yeses.all() == []
    b.settings.data["safety"]["remember_yes"] = True
    assert asks_then(b, "yes") and click(b).ok
    assert "Submit timesheet" in b.settings.yeses.ask_again("")  # what is remembered
    assert "Nothing forgotten" in b.settings.yeses.ask_again("zebra")
    assert b.settings.yeses.ask_again("timesheet").startswith("I will ask again")
    assert click(b).status == "needs_yes"


def test_off_learns_and_uses_nothing(tmp_path):
    b, f = remembering(tmp_path, remember_yes=False)
    assert asks_then(b, "yes") and b.settings.yeses.all() == []
    assert click(b).status == "needs_yes"
    on, _ = remembering(tmp_path)
    assert asks_then(on, "yes")
    assert click(b).status == "needs_yes"


def test_another_program_cannot_use_the_users_yes(tmp_path):
    b, f = remembering(tmp_path)
    assert asks_then(b, "yes")
    with safety_remembered.another_program():
        assert click(b).status == "needs_yes"
    assert click(b).ok


def test_nothing_private_is_kept(tmp_path):
    b, f = remembering(tmp_path)
    f.title = "Week 12 for Sam Lee"
    f.target = {**SUBMIT, "dialog": "Sam Lee worked 40 hours"}
    assert asks_then(b, "yes")
    kept = b.settings.yeses.path.read_text()
    assert "Submit timesheet" in kept and "Sam" not in kept and "40" not in kept and "routine" not in kept
    f.target = {"role": "AXButton", "title": "Submit sk-ant-api03-" + "a1B2" * 12}
    assert asks_then(b, "yes")
    assert b.settings.yeses.path.read_text() == kept             # redaction would change the name: not kept


def test_the_store_is_capped_and_survives_a_broken_file(tmp_path, monkeypatch):
    monkeypatch.setattr(safety_remembered, "MAX_YESES", 3)
    ys = safety_remembered.Yeses(tmp_path / "yeses.json")
    for i in range(5):
        ys.learn({"place": f"App {i}", "do": "quit", "why": "closes"})
    assert [y["place"] for y in ys.all()] == ["App 2", "App 3", "App 4"]
    assert [p.name for p in tmp_path.iterdir()] == ["yeses.json"]
    ys.path.write_text("{broken")
    assert ys.all() == [] and not ys.use({"place": "App 4", "do": "quit", "why": "closes"})


# ------------------------------------------------------------------ what cannot be undone waits for the last word
class Talker:
    """The user is mid-sentence; asked to wait, they finish it, with more words or without."""

    def __init__(self, why=None):
        self.why, self.waits, self.talking = why, 0, True

    def holding(self):
        return self.talking

    def until_they_stop(self):
        self.waits, self.talking = self.waits + 1, False
        return self.why


def test_what_cannot_be_undone_waits_until_they_stop():
    send = {"front_app": "Mail", "focused": {}, "secure_input": False, "target": {"role": "AXButton", "title": "Send"}}
    for why, verdict in ((None, "allow"), ("Not run: they said more", "block")):
        b = brain()
        b.decider = dq.FakeDecider({**JUDGE, "asked_for": 0.9})              # they asked for it, so it would run
        b.nova = Talker(why)
        v = b._safety("left_click", {}, send)
        assert v["verdict"] == verdict and b.nova.waits == 1
    assert "said more" in v["reason"]


def test_what_can_be_undone_never_waits():
    b = brain(confirmations=False)
    b.nova = Talker()
    link = {"front_app": "Mail", "focused": {}, "secure_input": False, "target": {"role": "AXButton", "title": "Archive"}}
    assert b._safety("left_click", {}, link)["verdict"] == "allow" and b.nova.waits == 0


def test_tools_that_send_or_hand_off_wait_too():
    b = brain()
    b.worktasks, ran = object(), []
    b.run_port_tool = lambda name, inp: ran.append(name) or "ok"
    for name in ("send_draft", "ask_agent", "agent_action"):
        b.nova = Talker("Not run: they said more")
        assert "said more" in b.run_tool(name, {}) and not ran
    b.nova = Talker()
    assert b.run_tool("send_draft", {}) == "ok" and b.nova.waits == 1
    b.nova = Talker()
    assert b.run_tool("see", {}) == "ok" and b.nova.waits == 0
