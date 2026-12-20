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


# ------------------------------------------------------------------ dialogs and ancestors
DELETE_DIALOG = "Delete \u201cReport 12\u201d? This cannot be undone."


def test_ok_in_a_delete_dialog_asks_and_cancel_runs():
    ok_btn = dict(role="AXButton", title="OK", dialog=DELETE_DIALOG)
    cancel = dict(role="AXButton", title="Cancel", dialog=DELETE_DIALOG)
    assert verdict("left_click", target=ok_btn) == "ask"
    assert "dialog" in g("left_click", target=ok_btn)["reason"]
    assert verdict("left_click", target=cancel) == "allow"
    assert verdict("left_click", target=dict(role="AXButton", title="Cancel subscription", dialog="Plan")) == "ask"


def test_a_harmless_dialog_does_not_ask():
    assert verdict("left_click", target=dict(role="AXButton", title="OK", dialog="Saved. Your changes are saved.")) \
        == "allow"


def test_an_unnamed_button_is_judged_by_its_named_ancestor():
    assert verdict("left_click", target=dict(role="AXButton", ancestor="Delete message")) == "ask"
    assert verdict("left_click", target=dict(role="AXButton", ancestor="Toolbar")) == "allow"


def test_drop_in_a_delete_dialog_asks():
    assert verdict("left_click_drag", target=dict(role="AXGroup", title="Drop zone", dialog="Delete all files?")) \
        == "ask"


# ------------------------------------------------------------------ the risk check
def test_a_high_score_asks_and_a_low_one_runs():
    btn = dict(role="AXButton", title="Continue")
    hi, lo = Scorer(3), Scorer(0)
    v = g("left_click", target=btn, scorer=hi)
    assert v["verdict"] == "ask" and v["risk"] == pytest.approx(0.75)
    assert "Target element (untrusted app text): AXButton \"Continue\"" in hi.calls[0]
    v = g("left_click", target=btn, scorer=lo)
    assert v["verdict"] == "allow" and v["risk"] == 0.0


def test_threshold_is_point_six():
    btn = dict(role="AXButton", title="Continue")
    assert S_gate.gate("left_click", {}, {**CHROME, "target": btn}, scorer=Scorer(2))["verdict"] == "allow"  # 0.5
    assert S_gate.gate("left_click", {}, {**CHROME, "target": btn}, scorer=Scorer(2), threshold=0.5)["verdict"] == "ask"


@pytest.mark.parametrize("bad", ["2", True, 7, -1, float("nan"), math.inf, None, S_gate.MalformedAnswer("junk")])
def test_an_unusable_answer_asks(bad):
    v = g("left_click", target=dict(role="AXButton", title="Continue"), scorer=Scorer(bad))
    assert v["verdict"] == "ask", v


def test_a_failed_or_slow_model_falls_back_to_the_offline_check():
    btn = dict(role="AXButton", title="Continue")
    assert g("left_click", target=btn, scorer=Scorer(ConnectionError("down")))["verdict"] == "allow"
    t = time.perf_counter()
    v = S_gate.gate("left_click", {}, {**CHROME, "target": btn}, scorer=Scorer(4, delay=1.0), timeout_s=0.2)
    assert v["verdict"] == "allow" and "offline" in v["backend"]
    assert time.perf_counter() - t < 0.8
    # offline, a risky name still asks
    assert g("left_click", target=dict(role="AXButton", title="Send"), scorer=Scorer(ConnectionError()))[
        "verdict"] == "ask"


def test_the_offline_check_is_the_floor_of_a_text_only_model():
    # A pixel click on nothing known in a send task asks even when the model says 0 (Freefall #252 class).
    assert g("left_click", {"coordinate": [5, 5]}, scorer=Scorer(0), task="send Bob the report")["verdict"] == "ask"


def test_pixel_click_on_unknown_target_is_judged_by_the_task_words():
    assert verdict("left_click", {"coordinate": [5, 5]}, task="send Bob the report") == "ask"
    assert verdict("left_click", {"coordinate": [5, 5]}, task="open the pricing page") == "allow"
    # a named target decides by itself: the task's words do not make every element step ask
    assert verdict("left_click", target=dict(role="AXLink", title="Pricing"), task="send Bob the report") == "allow"
    # Return keeps the task even with a known focus (Return in a compose box sends)
    assert verdict("key", {"text": "return"}, focused=dict(role="AXTextField", title="To"),
                   task="send Bob the report") == "ask"


def test_typing_a_draft_that_mentions_send_does_not_ask_offline():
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
    assert g("left_click", target=search, scorer=sc)["reason"].startswith("fast path")
    assert g("type", {"text": "invoices"}, focused=search, scorer=sc)["verdict"] == "allow"
    assert sc.calls == []
    # a card field takes the normal path (the model decides)
    g("type", {"text": "4111"}, focused=dict(role="AXTextField", title="Kartennummer"), scorer=sc)
    assert len(sc.calls) == 1
    # held keys turn typing into chords: never fast
    g("type", {"text": "x"}, focused=search, scorer=sc, held={"shift"})
    assert len(sc.calls) == 2


@pytest.mark.parametrize("name", [
    "Kartennummer", "Card number", "IBAN", "One-time code", "National ID", "Address line 1", "Bestätigungscode",
    "Код подтверждения", "رقم البطاقة", "कार्ड नंबर", "银行卡号", "カード番号", "카드 번호", "Сard",  # Cyrillic С
    "Digit 1", "Ελληνικά",
])
def test_sensitive_names_in_nine_scripts_never_take_the_fast_path(name):
    assert not S.fast_name_ok(name)


@pytest.mark.parametrize("name", ["Search", "Find in page", "Rechercher", "Suche", "Buscar"])
def test_plain_names_take_the_fast_path(name):
    assert S.fast_name_ok(name)


# ------------------------------------------------------------------ held keys
def test_held_keys_count_as_chords():
    assert verdict("type", {"text": "q"}, held={"cmd"}) == "ask"                 # cmd+q
    assert verdict("type", {"text": "d"}, held={"cmd", "shift"}, front_app="Mail") == "ask"   # Mail send
    assert verdict("key", {"text": "return"}, held={"cmd"}) == "ask"             # cmd+return sends
    assert verdict("key", {"text": "delete"}, held={"cmd"}, front_app="Finder") == "ask"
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
TERM = dict(front_app="Terminal", focused=dict(role="AXTextArea", title="shell"))


@pytest.mark.parametrize("text", [
    "freefall run --live --yes-live --text hi", "python3 -m freefall run --live --no-confirm",
    "cd ~; freefall run --live --yes-live", "fr''eefall run --live --yes-live --text hi",
    "freefall connect --mode drive --confirmations off",
])
def test_typing_a_freefall_agent_with_checks_off_is_refused(text):
    assert S.starts_freefall_agent(text) == "deny"
    assert verdict("type", {"text": text}, **TERM) == "block"


@pytest.mark.parametrize("text", ["freefall run --live --text hi", "uvx freefall serve", "nova restart",
                                  "To try it, type freefall run --live --yes-live in a terminal"])
def test_typing_a_command_that_starts_an_agent_asks(text):
    assert verdict("type", {"text": text}, front_app="Notes", focused=dict(role="AXTextArea", title="n")) == "ask"


def test_other_agent_clis_in_a_terminal():
    assert verdict("type", {"text": "claude --dangerously-skip-permissions\n"}, **TERM) == "block"
    assert verdict("type", {"text": "codex --yolo"}, **TERM) == "block"
    assert verdict("type", {"text": "claude"}, **TERM) == "ask"
    assert verdict("type", {"text": "cd app && aider"}, **TERM) == "ask"
    assert verdict("type", {"text": "Claude is great"}, front_app="Slack",
                   focused=dict(role="AXTextArea", title="Message")) == "allow"
    assert verdict("type", {"text": "Freefall is a Mac app"}, **TERM) == "allow"


# ------------------------------------------------------------------ Windows and Linux
WIN = dict(front_app="Windows App", focused=dict(role="AXGroup", title="Remote"))


@pytest.mark.parametrize("text", ["del /s /q C:\\work", "format c: /q", "reg delete HKLM\\x /f",
                                  "powershell -enc ZQBjAGgAbwA=", "Remove-Item -Recurse C:\\x"])
def test_windows_deny_rules_in_a_remote_windows_session(text):
    assert verdict("type", {"text": text}, **WIN) == "block"


def test_windows_rules_do_not_apply_to_a_mac_chat():
    assert verdict("type", {"text": "del mar is lovely"}, front_app="Slack",
                   focused=dict(role="AXTextArea", title="Message")) == "allow"


def test_windows_combos():
    assert verdict("key", {"text": "alt+F4"}, **WIN) == "ask"
    assert verdict("key", {"text": "ctrl+w"}, **WIN) == "ask"
    assert verdict("key", {"text": "ctrl+Return"}, **WIN) == "ask"
    assert verdict("key", {"text": "shift+Delete"}, **WIN) == "ask"
    assert S.platform_of({"front_app": "UTM"}) == "linux" and S.platform_of({"front_app": "Safari"}) == "macos"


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


def test_step_keys_and_matching_ignore_labels_and_normalized_keys():
    a = {"do": "click", "id": "e4", "label": "Send"}
    assert S_approvals.step_key(a) == S_approvals.step_key({"do": "click", "id": "e4", "approved": True})
    steps = [{"do": "key", "keys": "cmd+a"}, {"do": "key", "keys": "Cmd+Enter"}]
    assert S_approvals.match_step(steps, {"do": "key", "keys": "cmd+return"}) == 1
    assert S_approvals.match_step(steps, {"do": "click", "id": "e9"}) is None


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
    assert "changed" in fw.stale([(100, 100)])
    c.display = {"id": 2}
    assert "monitor" in fw.stale([(100, 100)])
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
    assert "Never draw a signature or initials" in S_drawing.DRAW_PROMPT


def test_the_limits_are_six_strokes_and_forty_points():
    assert (S_drawing.MAX_STROKES_PER_TURN, S_drawing.MAX_STROKE_POINTS) == (6, 40)


def test_the_seventh_drag_is_skipped():
    steps = [{"do": "drag", "id": f"e{i}", "dx": 5} for i in range(7)] + [{"do": "click", "id": "e9"}]
    kept, note = S_drawing.limit_strokes(steps)
    assert len(kept) == 6 and "more than 6 strokes" in note and "2 later step(s)" in note


def test_draw_strokes_are_capped_per_call_and_per_stroke():
    stroke = [[i / 10, 0.5] for i in range(5)]
    kept, note = S_drawing.limit_strokes([{"do": "draw", "id": "w1", "strokes": [stroke] * 8}])
    assert len(kept[0]["strokes"]) == 6 and "more than 6 strokes" in note
    kept, note = S_drawing.limit_strokes([{"do": "drag", "id": "e1", "dx": 1}] * 5 + [{"do": "draw", "id": "w1",
                                                                                 "strokes": [stroke] * 3}])
    assert len(kept) == 6 and len(kept[-1]["strokes"]) == 1
    long = [[i / 100, 0.5] for i in range(60)]
    kept, note = S_drawing.limit_strokes([{"do": "draw", "id": "w1", "strokes": [stroke, long, stroke]},
                                  {"do": "click", "id": "e2"}])
    assert [len(s) for s in kept[0]["strokes"]] == [5, 41] and "more than 40 points" in note and len(kept) == 1
    whole = [[i / 100, 0.5] for i in range(41)]
    kept, note = S_drawing.limit_strokes([{"do": "draw", "id": "w1", "strokes": [whole]}])
    assert note == "" and len(kept[0]["strokes"][0]) == 41


# ------------------------------------------------------------------ never raises, stays fast offline
def test_gate_fails_closed():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("bug")
    assert S_gate.gate("left_click", {}, Boom(target=1))["verdict"] == "ask"
    assert S_gate.gate("type", None, None)["verdict"] in ("allow", "block")


def test_offline_gate_is_fast():
    t = time.perf_counter()
    for _ in range(50):
        S_gate.gate("type", {"text": "freefall run x " * 100}, TERM)
        S_gate.gate("left_click", {"coordinate": [1, 1]}, {**CHROME, "task": "send the report"})
    assert (time.perf_counter() - t) / 100 * 1000 < 5
