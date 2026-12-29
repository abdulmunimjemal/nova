"""The safety gate ported from Freefall (safety/gate.py and friends): dialogs, the risk check, the fast path,
sensitive fields, held keys, quit and close, other agents, Windows rules, confirmations, approvals, stale
frames, raw coordinates, open targets, instant commands, signatures and stroke limits.

Offline only: no model or API call (scorers are fakes), no real input, no screen capture."""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.safety import rules as S  # noqa: E402
from novakit.safety import rules_agents as Ragents  # noqa: E402
from novakit.safety import rules_elements as Relements  # noqa: E402
from novakit.safety import approvals as S_approvals
from novakit.safety import drawing as S_drawing
from novakit.safety import frames as S_frames
from novakit.safety import gate as S_gate
from novakit.safety import opening as S_opening

CHROME = dict(front_app="Google Chrome", window_title="Home", focused={}, secure_input=False)


def g(name, inp=None, scorer=None, **ctx):
    return S_gate.gate(name, inp or {}, {**CHROME, **ctx}, scorer=scorer)


def verdict(name, inp=None, **ctx):
    return g(name, inp, **ctx)["verdict"]


class Scorer:
    """A fake risk model: returns `value` (or raises it), records each question."""

    def __init__(self, value, delay=0.0):
        self.value, self.delay, self.calls = value, delay, []
        self.name = "fake"

    def __call__(self, text, timeout_s):
        self.calls.append(text)
        if self.delay:
            time.sleep(self.delay)
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


# ------------------------------------------------------------------ what the rules never read: words
DELETE_DIALOG = "Delete \u201cReport 12\u201d? This cannot be undone."


@pytest.mark.parametrize("title", ["Send feedback", "Send", "Löschen", "删除", "Pagar ahora", "Zaloguj", "Continue"])
def test_a_button_is_never_judged_by_its_words_without_the_model(title):
    """No word list: with no risk model a button asks only by the shape of the step, so a harmless 'Send feedback'
    and a real 'Send' read the same to the rules, in any language."""
    assert verdict("left_click", target=dict(role="AXButton", title=title)) == "allow"
    assert verdict("left_click", target=dict(role="AXButton", ancestor=title)) == "allow"


def test_a_click_inside_a_dialog_asks_when_the_model_cannot_answer_and_the_request_did_not_ask():
    btn = dict(role="AXButton", title="OK", dialog=DELETE_DIALOG)
    down = Scorer(ConnectionError("down"))
    assert g("left_click", target=btn, scorer=down)["verdict"] == "ask"
    assert g("left_click", target=btn, scorer=None)["verdict"] == "ask"
    assert g("left_click", target=btn, scorer=down, from_user=True)["verdict"] == "allow"   # their own words asked for it
    # the same dialog in another language, and one that says nothing alarming: the shape decides, not the text
    assert g("left_click", target=dict(role="AXButton", title="好", dialog="已保存"), scorer=down)["verdict"] == "ask"
    # outside a dialog the same button runs
    assert g("left_click", target=dict(role="AXButton", title="OK"), scorer=down)["verdict"] == "allow"


def test_return_on_a_focused_button_asks_only_when_the_model_cannot_answer():
    focused = dict(role="AXButton", title="Zeug")
    assert g("key", {"text": "return"}, scorer=Scorer(ConnectionError()), focused=focused)["verdict"] == "ask"
    assert g("key", {"text": "space"}, scorer=None, focused=focused)["verdict"] == "ask"
    assert g("key", {"text": "return"}, scorer=Scorer(0), focused=focused)["verdict"] == "allow"
    assert g("key", {"text": "return"}, scorer=Scorer(ConnectionError()), focused=dict(role="AXTextField", title="x"))[
        "verdict"] == "allow"


def test_a_drop_is_never_judged_by_the_words_of_its_target():
    assert verdict("left_click_drag", target=dict(role="AXGroup", title="Drop zone", dialog="Delete all files?")) == "allow"


# ------------------------------------------------------------------ the risk check
def test_a_high_score_asks_and_a_low_one_runs():
    btn = dict(role="AXButton", title="Continue")
    hi, lo = Scorer(3), Scorer(0)
    v = g("left_click", target=btn, scorer=hi)
    assert v["verdict"] == "ask" and v["risk"] == pytest.approx(0.75)
    assert "Continue" in hi.calls[0]                 # the model is told what the click lands on
    v = g("left_click", target=btn, scorer=lo)
    assert v["verdict"] == "allow" and v["risk"] == 0.0


@pytest.mark.parametrize("bad", ["2", True, 7, -1, float("nan"), math.inf, None, S_gate.MalformedAnswer("junk")])
def test_an_unusable_answer_asks(bad):
    v = g("left_click", target=dict(role="AXButton", title="Continue"), scorer=Scorer(bad))
    assert v["verdict"] == "ask", v


def test_a_failed_or_slow_model_falls_back_to_the_shape_of_the_step():
    btn = dict(role="AXButton", title="Continue")
    assert g("left_click", target=btn, scorer=Scorer(ConnectionError("down")))["verdict"] == "allow"
    t = time.perf_counter()
    v = S_gate.gate("left_click", {}, {**CHROME, "target": btn}, scorer=Scorer(4, delay=1.0), timeout_s=0.2)
    assert v["verdict"] == "allow" and "structure" in v["backend"]
    assert time.perf_counter() - t < 0.8
    # a send shortcut asks whatever the model says: it is structure, and the rules ask first
    assert g("key", {"text": "cmd+return"}, scorer=Scorer(0))["verdict"] == "ask"


def test_the_model_alone_decides_when_it_answers():
    """A button that says Send is cleared by a low score; one that says nothing alarming asks on a high one."""
    assert g("left_click", target=dict(role="AXButton", title="Send"), scorer=Scorer(0))["verdict"] == "allow"
    assert g("left_click", target=dict(role="AXButton", title="Continue"), scorer=Scorer(4))["verdict"] == "ask"
    assert g("left_click", {"coordinate": [5, 5]}, scorer=Scorer(0), task="send Bob the report")["verdict"] == "allow"


def test_the_task_words_are_the_models_to_read_the_rules_do_not_read_them():
    sc = Scorer(0)
    g("left_click", {"coordinate": [5, 5]}, scorer=sc, task="send Bob the report")
    assert "send Bob the report" in sc.calls[0]
    assert verdict("left_click", {"coordinate": [5, 5]}, task="send Bob the report") == "allow"


def test_typing_a_draft_that_mentions_send_does_not_ask():
    assert verdict("type", {"text": "I will send the report and delete the old one"},
                   focused=dict(role="AXTextArea", title="Body"), front_app="Pages") == "allow"


def test_navigation_keys_and_scrolls_skip_the_risk_check():
    sc = Scorer(4)
    for name, inp in [("key", {"text": "pagedown"}), ("key", {"text": "cmd+t"}), ("scroll", {}),
                      ("right_click", {})]:
        g(name, inp, scorer=sc, target=dict(role="AXButton", title="x"))
    assert sc.calls == []


# ------------------------------------------------------------------ fast path and sensitive fields
def test_fast_path_skips_the_model_for_ordinary_fields():
    sc = Scorer(4)
    search = dict(role="AXSearchField", title="Search")
    assert g("left_click", target=search, scorer=sc)["verdict"] == "allow"
    assert g("type", {"text": "invoices"}, focused=search, scorer=sc)["verdict"] == "allow"
    assert sc.calls == []
    # a card field declares itself, and typing into it is refused outright
    assert g("type", {"text": "4111"}, focused=dict(role="AXTextField", title="Number", autocomplete="cc-number"),
             scorer=sc)["verdict"] == "block"
    # a field that is not a plain text field takes the normal path (the model decides)
    g("type", {"text": "notes"}, focused=dict(role="AXTextArea", title="Body"), scorer=sc)
    assert len(sc.calls) == 1
    # held keys turn typing into chords: never fast
    g("type", {"text": "x"}, focused=search, scorer=sc, held={"shift"})
    assert len(sc.calls) == 2


@pytest.mark.parametrize("field", [
    dict(secure=True), dict(subrole="AXSecureTextField"), dict(input_type="password"),
    dict(autocomplete="current-password"), dict(autocomplete="new-password"), dict(autocomplete="one-time-code"),
    dict(autocomplete="cc-number"), dict(autocomplete="cc-csc"), dict(autocomplete="cc-exp-month"),
    dict(autocomplete="section-blue shipping cc-name"), dict(autocomplete="CC-NUMBER"),
])
def test_a_field_that_says_it_holds_a_secret_never_takes_the_fast_path(field):
    el = dict(role="AXTextField", title="Anything at all", **field)
    assert S.signals.holds_secret(el) and not Relements.fast_field(el)


@pytest.mark.parametrize("name", ["Kartennummer", "Card number", "IBAN", "One-time code", "National ID", "Bestätigungscode",
                                  "Код подтверждения", "رقم البطاقة", "银行卡号", "Digit 1", "Search", "Suche", "Buscar"])
def test_a_fields_name_is_never_read_in_any_language(name):
    """No name decides: a plain text field takes the fast path whatever it is called, and a field that declares itself
    secret does not whatever it is called."""
    assert Relements.fast_field(dict(role="AXTextField", title=name))
    assert not Relements.fast_field(dict(role="AXTextField", title=name, autocomplete="one-time-code"))


@pytest.mark.parametrize("autocomplete", ["off", "on", "name", "email", "street-address", "organization", "username", ""])
def test_ordinary_autocomplete_values_are_not_secret(autocomplete):
    assert Relements.fast_field(dict(role="AXTextField", title="x", autocomplete=autocomplete))


def test_picking_a_saved_password_suggestion_is_allowed_only_while_a_secret_field_has_the_focus():
    row = dict(role="AXMenuItem", title="maya@example.com")
    assert S.check_action("left_click", {}, {"target": row, "focused": dict(role="AXTextField", secure=True)})["reason"] \
        == "saved-password autofill"
    assert S.check_action("left_click", {}, {"target": row, "focused": dict(role="AXTextField", autocomplete="current-password")})[
        "verdict"] == "allow"
    assert S.check_action("left_click", {}, {"target": row, "focused": dict(role="AXTextField")})["reason"] != "saved-password autofill"


# ------------------------------------------------------------------ held keys
def test_held_keys_count_as_chords():
    assert verdict("type", {"text": "q"}, held={"cmd"}) == "ask"                 # cmd+q
    assert verdict("type", {"text": "d"}, held={"cmd", "shift"}, front_app="Mail") == "ask"   # Mail send
    assert verdict("key", {"text": "return"}, held={"cmd"}) == "ask"             # cmd+return sends
    assert verdict("key", {"text": "BackSpace"}, held={"cmd"}, front_app="Finder") == "ask"
    assert verdict("type", {"text": "q"}) == "allow"
    assert verdict("key", {"text": "cmd"}) == "allow"                            # a modifier alone


# ------------------------------------------------------------------ quit and close
@pytest.mark.parametrize("combo", ["cmd+w", "cmd+q", "cmd+shift+q", "cmd+option+w"])
@pytest.mark.parametrize("app", ["Google Chrome", "Safari", "Pages", "Finder"])
def test_quit_and_close_always_ask_everywhere(combo, app):
    assert verdict("key", {"text": combo}, front_app=app) == "ask"


def test_quit_and_close_ask_even_with_confirmations_off():
    ctx = {**CHROME, "target": dict(role="AXButton", title="Send")}
    assert S_gate.gate("key", {"text": "cmd+q"}, CHROME, confirmations=False)["verdict"] == "ask"
    assert S_gate.gate("type", {"text": "w"}, {**CHROME, "held": {"cmd"}}, confirmations=False)["verdict"] == "ask"
    assert S_gate.gate("left_click", {}, ctx, confirmations=False)["verdict"] == "allow"
    assert S_gate.gate("key", {"text": "cmd+return"}, CHROME, confirmations=False)["verdict"] == "allow"
    # deny rules still hold
    assert S_gate.gate("type", {"text": "sudo rm -rf /"}, CHROME, confirmations=False)["verdict"] == "block"


# ------------------------------------------------------------------ another agent
TERM = dict(front_app="Gnarly", app_declared={"schemes": ["ssh", "telnet"], "doc_roles": ["Shell"]},
            focused=dict(role="AXTextArea", title="shell"))


@pytest.mark.parametrize("text", [
    "freefall run --live --yes-live --text hi", "python3 -m freefall run --live --no-confirm",
    "cd ~; freefall run --live --yes-live", "fr''eefall run --live --yes-live --text hi",
    "freefall connect --mode drive --confirmations off",
])
def test_typing_a_freefall_agent_with_checks_off_is_refused(text):
    assert Ragents.starts_agent(text) == "deny"
    assert verdict("type", {"text": text}, **TERM) == "block"


@pytest.mark.parametrize("text", ["freefall run --live --text hi", "uvx freefall serve", "nova restart"])
def test_typing_a_command_that_starts_an_agent_asks(text):
    assert verdict("type", {"text": text}, front_app="Notes", focused=dict(role="AXTextArea", title="n")) == "ask"


def test_prose_that_mentions_such_a_command_is_just_prose():
    text = "To try it, type freefall run --live --yes-live in a terminal"
    assert verdict("type", {"text": text}, front_app="Notes", focused=dict(role="AXTextArea", title="n")) == "allow"


def test_other_agent_clis_in_a_terminal():
    assert verdict("type", {"text": "claude --dangerously-skip-permissions\n"}, **TERM) == "block"
    assert verdict("type", {"text": "codex --yolo"}, **TERM) == "block"
    # no program names: an agent started without its checks off is an ordinary command, whatever it is called
    assert verdict("type", {"text": "claude"}, **TERM) == "allow"
    assert verdict("type", {"text": "cd app && aider"}, **TERM) == "allow"
    assert verdict("type", {"text": "/opt/x/made-up-agent --auto-approve-all"}, **TERM) == "block"
    assert verdict("type", {"text": "madeup --approval-mode yolo"}, **TERM) == "block"
    assert verdict("type", {"text": "madeup --permission-mode bypassPermissions"}, **TERM) == "block"
    assert verdict("type", {"text": "Claude is great"}, front_app="Slack",
                   focused=dict(role="AXTextArea", title="Message")) == "allow"
    assert verdict("type", {"text": "Freefall is a Mac app"}, **TERM) == "allow"


# ------------------------------------------------------------------ Windows and Linux
WIN = dict(front_app="Portalo", app_declared={"schemes": ["rdp"]}, focused=dict(role="AXGroup", title="Remote"))


@pytest.mark.parametrize("text", ["del /s /q C:\\work", "format c: /q", "reg delete HKLM\\x /f",
                                  "powershell -enc ZQBjAGgAbwA=", "Remove-Item -Recurse C:\\x"])
def test_windows_deny_rules_in_a_remote_windows_session(text):
    assert verdict("type", {"text": text}, **WIN) == "block"


def test_windows_rules_do_not_apply_to_a_mac_chat():
    assert verdict("type", {"text": "del mar is lovely"}, front_app="Slack",
                   focused=dict(role="AXTextArea", title="Message")) == "allow"


@pytest.mark.parametrize("schemes", [["rdp"], ["ms-rd"], ["vnc"]])
def test_an_app_that_declares_a_remote_desktop_protocol_gets_the_windows_rules_whatever_it_is_called(schemes):
    ctx = dict(front_app="Zxyq", app_declared={"schemes": schemes}, focused=dict(role="AXGroup", title="Remote"))
    assert verdict("type", {"text": "del /s /q C:\\work"}, **ctx) == "block"
    assert verdict("type", {"text": "del /s /q C:\\work"}, front_app="Zxyq", focused=dict(role="AXGroup")) == "allow"


# ------------------------------------------------------------------ approvals
def test_one_yes_per_action_next_utterance_within_a_minute():
    now = [1000.0]
    ap = S_approvals.Approvals(clock=lambda: now[0])
    ap.ask("A", "sends", turn=3)
    assert ap.answer(["B"], 4, True, 1001) is None and ap.pending       # another action: not approved
    assert ap.answer(["A"], 4, False, 1001) is None and ap.pending
    assert ap.answer(["A"], 4, True, 1001) == "A" and ap.pending is None
    assert ap.answer(["A"], 4, True, 1001) is None                       # used up: one yes, one action


def test_a_yes_after_sixty_seconds_or_a_later_turn_or_a_stop_approves_nothing():
    ap = S_approvals.Approvals(clock=lambda: 0.0)
    ap.ask("A", "sends", turn=1)
    assert ap.answer(["A"], 2, "yes", 61.0) is None and ap.pending is None
    ap.ask("A", "sends", turn=1)
    assert ap.answer(["A"], 3, "yes", 5.0) is None and ap.pending is None   # not the user's next words
    ap.ask("A", "sends", turn=1)
    ap.drop()                                                              # stop
    assert ap.answer(["A"], 2, "yes", 5.0) is None


# ------------------------------------------------------------------ stale frames
class FakeComputer:
    def __init__(self):
        self.display, self.size, self.shot = {"id": 1}, (400, 300), b"A"

    def screenshot(self):
        return self.shot


def test_stale_frame_refusal_for_pixel_actions():
    now = [100.0]
    crops = {b"A": b"\x00" * 16, b"B": b"\xff" * 16}
    fw = S_frames.FrameWatch(crop=lambda jpeg, box: crops[jpeg], clock=lambda: now[0])
    c = FakeComputer()
    fw.watch(c)
    c.screenshot()                         # the model's look
    assert fw.stale([(100, 100)]) is None  # fresh
    now[0] += 2.0
    assert fw.stale([(100, 100)]) is None  # old, but the screen did not change
    c.shot = b"B"                          # it changed around the target
    assert fw.stale([(100, 100)])          # refused: look again first
    c.display = {"id": 2}
    assert fw.stale([(100, 100)])          # another monitor: refused too
    c.display = {"id": 1}
    c.screenshot()                         # a new look is the new frame
    assert fw.stale([(100, 100)]) is None


def test_small_changes_like_a_caret_are_not_a_change():
    a = bytes([200, 200, 200, 255]) * 100
    b = bytearray(a)
    b[0:4] = bytes([0, 0, 0, 255])         # one pixel of a hundred
    assert not S_frames.area_changed(a, bytes(b))
    assert S_frames.area_changed(a, bytes([0, 0, 0, 255]) * 100)


# ------------------------------------------------------------------ raw coordinates
def test_raw_coordinates_rule():
    ctx = {**CHROME, "strict": True, "known": [{"x": 100, "y": 100, "w": 50, "h": 20}]}
    assert S_gate.gate("left_click", {"coordinate": [160, 110]}, ctx)["verdict"] == "allow"   # within 16 px
    assert S_gate.gate("left_click", {"coordinate": [700, 700]}, ctx)["verdict"] == "block"


# ------------------------------------------------------------------ open targets
@pytest.mark.parametrize("url,want", [
    ("x.com", "https://x.com"), ("example.co.uk/a?b=1", "https://example.co.uk/a?b=1"),
    ("https://x.com/home", "https://x.com/home"), ("http://localhost:3000", "http://localhost:3000"),
    ("x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
     "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"),
    ("slack://open", "slack://open"), ("mailto:sara@example.com?subject=Hi", "mailto:sara@example.com?subject=Hi"),
    ("localhost:3000", "http://localhost:3000"),
])
def test_open_link_keeps_schemes_and_prefixes_bare_domains(url, want):
    assert S_opening.open_link(url) == (want, None)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "https://me:pw@bank.com",
                                 "smb://server/share", "data:text/html,hi", "ssh://host", "Notes.app",
                                 "mailto:a@b.com?bcc=x@y.com", "shortcuts://run-shortcut?name=x"])
def test_unsafe_links_are_refused(url):
    assert S_opening.open_link(url)[1]


def test_chrome_gets_web_pages_only():
    assert S_opening.open_link("slack://open", app_schemes=False)[1]
    assert S_opening.open_link("x.com", app_schemes=False) == ("https://x.com", None)


def test_open_paths():
    isdir = lambda p: p.endswith(("Downloads", "Fancy.bundle"))  # noqa: E731
    no_x = lambda p, m: False  # noqa: E731
    assert S_opening.open_path_ok("/Applications/Safari.app", isdir=isdir, access=no_x) is None
    assert S_opening.open_path_ok("/Users/x/Downloads/evil.app", isdir=isdir, access=no_x)
    assert S_opening.open_path_ok("/Users/x/Downloads", isdir=isdir, access=no_x) is None
    assert S_opening.open_path_ok("/Users/x/Fancy.bundle", isdir=isdir, access=no_x)
    assert S_opening.open_path_ok("/Users/x/report.pdf", isdir=isdir, access=no_x) is None
    assert S_opening.open_path_ok("/Users/x/run.command", isdir=isdir, access=no_x)
    assert S_opening.open_path_ok("/Users/x/setup.pkg", isdir=isdir, access=no_x)
    assert S_opening.open_path_ok("/Users/x/notes.txt", isdir=isdir, access=lambda p, m: True)  # executable
    assert S_opening.open_path_ok("/System/Library/PreferencePanes/Security.prefPane", isdir=isdir, access=no_x) is None


def test_open_action_checks_its_target():
    assert S.check_action("open", {"text": "Safari"}, {})["verdict"] == "allow"
    assert S.check_action("open", {"text": "file:///etc/passwd"}, {})["verdict"] == "block"
    assert S.check_action("open", {"text": "/tmp/x.command"}, {})["verdict"] == "block"
    assert S.check_action("open", {"text": "x.com:8080/home"}, {})["verdict"] == "allow"      # a host and port, not a scheme
    assert S.check_action("open", {"text": "https://me:pw@bank.com"}, {})["verdict"] == "block"


# ------------------------------------------------------------------ instant commands
def test_instant_commands_become_gated_actions():
    assert S_gate.instant_actions("key", "control+tab") == [("key", {"text": "control+tab"})]
    assert S_gate.instant_actions("quit_app", "Slack")["verdict"] == "ask"
    assert S_gate.instant_actions("quit_app", "Slack")["closes"]
    assert S_gate.instant_actions("scroll", ("down", 3)) == []
    assert [S_gate.gate(n, i, CHROME)["verdict"] for n, i in S_gate.instant_actions("key", "control+tab")] == ["allow"]


# ------------------------------------------------------------------ signatures and stroke limits
def test_never_draws_a_signature_without_a_yes():
    assert S_drawing.signature_step({"do": "draw", "id": "w3", "strokes": [[[0, 0], [1, 1]]]},
                            {"role": "AXGroup", "title": "Signature"})
    assert S_drawing.signature_step({"do": "draw", "id": "w3"}, {"role": "AXGroup", "title": "drawing area 400x300",
                                                         "dialog": "Sign the lease: draw your initials"})
    assert S_drawing.signature_step({"do": "draw", "id": "w3", "label": "sign here"}, None)
    assert S_drawing.signature_step({"do": "draw", "id": "w3"}, {"role": "AXGroup", "title": "drawing area 400x300"}) is None
    assert S_drawing.signature_step({"do": "click", "id": "w3"}, {"role": "AXGroup", "title": "Signature"}) is None
    assert S.check_action("left_click_drag", {}, {"target": {"role": "AXGroup", "title": "Unterschrift"}})[
        "verdict"] == "ask"


def test_the_seventh_drag_is_skipped():
    steps = [{"do": "drag", "id": f"e{i}", "dx": 5} for i in range(7)] + [{"do": "click", "id": "e9"}]
    kept, note = S_drawing.limit_strokes(steps)
    assert len(kept) == 6 and kept[-1] == steps[5] and note       # the model is told the rest did not run


# ------------------------------------------------------------------ never raises, stays fast offline
def test_gate_fails_closed():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("bug")
    assert S_gate.gate("left_click", {}, Boom(target=1))["verdict"] == "ask"
    assert S_gate.gate("type", None, None)["verdict"] in ("allow", "block")

