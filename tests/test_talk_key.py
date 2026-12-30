"""The talk key and the listening modes (novakit/voice/listen/hotkeys.py, novakit/voice/listen/listen_mode.py).

Right Option on its own: a tap switches between listening to everything (active) and only when called (passive), a
hold is push to talk. Fakes only: no test reads this Mac's keys, posts input or calls a model.
"""
import json
import queue
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest

from novakit.core.clockwork import Clockwork
from novakit.app import loop as nova_loop
from novakit.speech.gate import Say, SayKind
from novakit.app import runtime as nova_runtime
from novakit.brain.decide import heard_gate, orders
from novakit.settings import Settings
from novakit.settings import registry
from novakit.ui import overlay_state
from novakit.ui.overlay import client as overlay_client
from novakit.ui.overlay import nova_overlay
from novakit.voice.listen import hotkeys as hk
from novakit.voice.listen import hotkeys_conflicts as HKconflicts
from novakit.voice.listen import hotkeys_shortcut as HKshortcut
from novakit.voice.listen import listen_mode as lm_mod
from novakit.voice.listen import wake


# ----------------------------------------------------------------------------- fakes
class Keys:
    """The keyboard as KeyMonitor polls it: held key codes, modifier flags, seconds since another key or click."""

    def __init__(self):
        self.down, self.flags, self.t, self.other_at = set(), 0, 1000.0, -1e6

    def state(self, code):
        return code in self.down

    def since(self):
        return self.t - self.other_at

    def clock(self):
        return self.t


def solo_monitor(keys, tap_s=0.35):
    ev = []
    m = hk.KeyMonitor(keys.state, lambda: keys.flags, other_since=keys.since, clock=keys.clock)
    m.bind_solo("talk", hk.DEFAULT_TALK, lambda: ev.append("tap"), lambda: ev.append("hold"),
                lambda: ev.append("release"), lambda: ev.append("cancel"), tap_s=tap_s)
    return m, ev


def press(keys, m, ms, code=HKshortcut.RIGHT_OPTION, flags=HKshortcut.FLAG_BITS["option"], during=None):
    """Hold `code` for `ms` milliseconds, polled every 30 ms; `during(keys)` runs halfway through."""
    keys.down.add(code)
    keys.flags |= flags
    m.tick()
    steps = max(1, int(ms / 30))
    for i in range(steps):
        keys.t += 0.03
        if during and i == steps // 2:
            during(keys)
        m.tick()
    keys.down.discard(code)
    keys.flags &= ~flags
    keys.t += 0.03
    m.tick()


# ----------------------------------------------------------------------------- tap or hold
def test_key_monitor_tap_and_hold():
    k = Keys()
    m, ev = solo_monitor(k)
    press(k, m, 120)
    assert ev == ["tap"]
    press(k, m, 900)
    assert ev == ["tap", "hold", "release"]


def test_another_key_during_the_press_never_toggles():
    k = Keys()
    m, ev = solo_monitor(k)

    def typed(keys):                     # ⌥E for an accent: another key went down while Right Option was held
        keys.other_at = keys.t
    press(k, m, 150, during=typed)
    assert ev == []
    # a click or key after the hold started: push to talk is cancelled (dropped), still no tap
    k2 = Keys()
    m2, ev2 = solo_monitor(k2)
    k2.down.add(HKshortcut.RIGHT_OPTION)
    k2.flags |= HKshortcut.FLAG_BITS["option"]
    for _ in range(15):
        m2.tick()
        k2.t += 0.03
    assert ev2 == ["hold"]
    k2.other_at = k2.t                   # ⌥-click on a link
    m2.tick()
    k2.down.clear()
    k2.flags = 0
    k2.t += 0.03
    m2.tick()
    assert ev2 == ["hold", "cancel"]


def test_another_modifier_or_a_key_just_before_is_not_a_tap():
    k = Keys()
    m, ev = solo_monitor(k)
    press(k, m, 120, flags=HKshortcut.FLAG_BITS["option"] | HKshortcut.FLAG_BITS["cmd"])     # ⌘ held too: a shortcut
    assert ev == []
    k.other_at = k.t - 0.01              # still typing when Right Option went down
    press(k, m, 120)
    assert ev == []
    k.t += 1.0                           # a pause, then a clean tap
    press(k, m, 120)
    assert ev == ["tap"]
    k.flags = 0x0001_0000                # Caps Lock on: not another modifier
    press(k, m, 120)
    assert ev == ["tap", "tap"]


# ----------------------------------------------------------------------------- the key itself
def test_talk_key_by_voice_goes_through_the_settings_path(tmp_path):
    st = Settings(tmp_path / "s.json")
    assert st.get()["hotkeys"]["talk"] == "rightoption"                          # a new install
    out = registry.find("hotkeys.talk").validate("hotkeys.talk", "right command", st.get())   # the talk key's own rule
    assert out == ("rightcmd", None)
    from novakit.settings import run_settings_tool
    r = run_settings_tool("update_settings", {"changes": [{"key": "hotkeys.talk", "value": "control shift space"}]}, st)
    assert r.startswith("Changed") and st.get()["hotkeys"]["talk"] == "control+shift+space"
    r = run_settings_tool("update_settings", {"changes": [{"key": "hotkeys.talk", "value": "make it shift"}]}, st)
    assert r.startswith("Nothing changed")
    r = run_settings_tool("update_settings", {"changes": [{"key": "hotkeys.talk", "value": "shift"}]}, st)
    assert "Shift on its own is used for typing capitals" in r and st.get()["hotkeys"]["talk"] == "control+shift+space"
    assert st.update({"hotkeys.tap_ms": "100"}).startswith("Nothing changed")
    assert st.update({"hotkeys.tap_ms": "500ms"}).startswith("Changed") and st.get()["hotkeys"]["tap_ms"] == 500


def test_hotkeys_bind_the_tap_and_the_hold_from_settings(tmp_path):
    st = Settings(tmp_path / "s.json")
    k = Keys()
    m = hk.KeyMonitor(k.state, lambda: k.flags, other_since=k.since, clock=k.clock)
    fired = []
    h = hk.Hotkeys(st, lambda: fired.append("down"), lambda: fired.append("up"), lambda: None, lambda: None,
                   monitor=m, confirm=hk.ConfirmKeys(), on_talk_tap=lambda: fired.append("tap"),
                   on_talk_cancel=lambda: fired.append("cancel"))
    h.apply()
    assert m.bindings["talk"].taphold is not None
    press(k, m, 90)
    press(k, m, 600)
    assert fired == ["tap", "down", "up"]
    assert "tap Right ⌥" in h.describe()
    st.update({"hotkeys.talk": "control+shift+space"})                          # a combination: hold to talk
    h.apply()
    assert m.bindings["talk"].taphold is None and m.bindings["talk"].shortcut == HKconflicts.FALLBACK_TALK
    assert "hold ⌃⇧Space to talk" in h.describe()


# ----------------------------------------------------------------------------- moving to Right Option
def saved(tmp_path, talk, changes=()):
    (tmp_path / "s.json").write_text(json.dumps({"hotkeys": {"talk": talk}}))
    with open(tmp_path / "s-changes.jsonl", "w") as f:
        for c in changes:
            f.write(json.dumps(c) + "\n")
    return Settings(tmp_path / "s.json")


def test_an_old_default_he_never_picked_moves_once(tmp_path):
    st = saved(tmp_path, "control+shift+space",
               [{"source": "hotkeys", "key": "hotkeys.talk", "old": "control+space", "new": "control+shift+space"}])
    note = hk.migrate_talk_key_once(st)
    assert "Right Option" in note and st.get()["hotkeys"]["talk"] == "rightoption"
    st.update({"hotkeys.talk": "control+shift+space"})                          # the user goes back on purpose
    assert hk.migrate_talk_key_once(st) is None
    assert st.get()["hotkeys"]["talk"] == "control+shift+space"


def test_migration_keeps_a_key_he_picked(tmp_path):
    for picked in ("control+space", "control+option+t"):
        d = tmp_path / picked
        d.mkdir()
        st = saved(d, picked, [{"source": "nova", "key": "hotkeys.talk", "old": "control+space", "new": picked}])
        assert hk.migrate_talk_key_once(st) is None
        assert st.get()["hotkeys"]["talk"] == picked and st.get()["hotkeys"]["talk_key_updated"]
    d = tmp_path / "window"
    d.mkdir()
    st = saved(d, "control+space", [{"source": "window", "key": "hotkeys.talk", "old": "x", "new": "control+space"}])
    assert hk.migrate_talk_key_once(st) is None and st.get()["hotkeys"]["talk"] == "control+space"
    d = tmp_path / "other"
    d.mkdir()
    st = saved(d, "control+option+t")                                            # not an old default: kept
    assert hk.migrate_talk_key_once(st) is None and st.get()["hotkeys"]["talk"] == "control+option+t"


# ----------------------------------------------------------------------------- push to talk dropped on a combination
def ptt_run(cancel):
    import numpy as np
    from novakit.voice.listen import listener as nova_listener
    audio = SimpleNamespace(mic=queue.Queue(), speaking=False, drain_mic=lambda: None)
    frame = lambda lv: np.full(nova_listener.FRAME, lv, dtype=np.float32)   # noqa: E731
    for _ in range(30):
        audio.mic.put(frame(0.001))                                        # calibration
    ev = queue.Queue()
    lis = nova_listener.Listener(audio, ev, overlay_state.NullOverlay(), 0.4)
    lis.ptt_down()
    threading.Thread(target=lis.run, daemon=True).start()
    for _ in range(10):
        audio.mic.put(frame(0.1))
    end = time.monotonic() + 3
    while not audio.mic.empty() and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.05)
    lis.ptt_cancel() if cancel else lis.ptt_up()
    for _ in range(10):
        audio.mic.put(frame(0.1))
    try:
        return ev.get(timeout=1.0), lis
    except queue.Empty:
        return None, lis


def test_push_to_talk_cancelled_by_a_key_combination_is_dropped():
    got, lis = ptt_run(cancel=False)
    assert got is not None and got[3]["ptt"] is True                      # a normal hold: heard, for Nova
    got, lis = ptt_run(cancel=True)
    assert got is None and lis._ptt_drop is False                         # dropped once, then ready again


# ----------------------------------------------------------------------------- listening modes
# ----------------------------------------------------------------------------- Nova: the tap, the voice, the loop
class Audio:
    speaking = False

    def __init__(self):
        self.played = []

    def play(self, clip):
        self.played.append(clip)

    def flush(self):
        pass


class Listener:
    def __init__(self):
        self.in_speech, self.show_level, self.cancelled = False, False, 0

    def ptt_cancel(self):
        self.cancelled += 1


class FakeOrders:
    """The model on this Mac: what the words in `heard` want from Nova; all else is something for the bigger model."""

    def __init__(self, **heard):
        self.heard = heard

    def config(self):
        return {"intent": "off"}

    def turn(self, text):
        return None

    def ask_choice(self, state, questions):
        said = state.rsplit('Somebody said: "', 1)[-1].rstrip('"')
        want = self.heard.get(said, "else")
        got = {"wants": {n: float(n == want) for n in orders.NAMES}, "more": {"only": 1.0, "also": 0.0, "none": 0.0}}
        return SimpleNamespace(wait=lambda t: got if set(questions) == set(orders.QUESTIONS) else None)


def a_nova(tmp_path, mode="passive"):
    st = Settings(tmp_path / "s.json")
    st.update({"listening.mode": mode, "provider.name": "anthropic", "speech.decide": "model"})
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    n.inject_lock, n.injected = threading.Lock(), []
    logs, states, modes = [], [], []
    n.overlay = SimpleNamespace(state=states.append, mode=modes.append, caption=lambda *a: None, show=lambda: None)
    n.states, n.modes, n.logs = states, modes, logs
    n.brain = SimpleNamespace(settings=st, history=[], archive=lambda *a, **k: None, approvals=None,
                              begin_session=lambda: None, note_user_turn=lambda q, yes=False: None, hearing=SimpleNamespace(
                                  apply=lambda t: t), session_id="s1", sleep_requested=False, agents=None,
                              drop_approval=lambda *a: None, target_attention=lambda *a: None)
    n.audio, n.listener = Audio(), Listener()
    n.events, n.paused, n.ui_state, n.ui, n.menubar, n.wiring = queue.Queue(), False, "sleeping", None, None, None
    n.awake_until, n.last_active, n.last_speech_at, n.busy = 0.0, time.time(), time.time(), False
    n.decider = FakeOrders()
    n.mode_clips = {"active": "CLIP-ACTIVE", "passive": "CLIP-PASSIVE"}
    n.listen_mode = lm_mod.ListenMode(st, log=logs.append)
    n.listen_mode.on_change = n._on_listen_mode
    return n


def test_a_tap_of_the_talk_key_toggles_and_confirms_at_once(tmp_path):
    n = a_nova(tmp_path)
    t0 = time.perf_counter()
    n._talk_tap()
    assert (time.perf_counter() - t0) < 0.05
    assert n.listen_mode.active and n.audio.played == ["CLIP-ACTIVE"]
    assert n.logs == ["  (listening: active, by Right Option)"]
    assert n.modes == ["active"] and n.states[-1] == "listening" and n.awake_until > time.time()
    n._talk_tap()
    assert not n.listen_mode.active and n.audio.played[-1] == "CLIP-PASSIVE" and n.modes[-1] == "passive"
    n._ptt_cancel()
    assert n.listener.cancelled == 1
    n.decider = FakeOrders()
    n.mode_clips = {}                                         # not made yet: the main loop says it
    n._talk_tap()
    assert n.events.get_nowait() == ("offer", Say("Listening to everything.", SayKind.MODE))
    n.paused = True                                           # listening paused from the menu bar: nothing
    n._talk_tap()
    assert n.listen_mode.active


def test_active_goes_back_to_passive_on_idle_and_on_an_ending(tmp_path):
    n = a_nova(tmp_path, "active")
    n.follow_up_s = lambda: 180.0
    n.last_active = n.last_speech_at = time.time() - 11 * 60
    n.listen_mode.since = time.time() - 11 * 60
    assert n.active_idle_check() is True
    assert not n.listen_mode.active and n.logs[-1] == "  (listening: passive, after 10 min of quiet)"
    assert n.states[-1] == "sleeping" and n.awake_until == 0
    n.listen_mode.set("active", "by voice")
    n.go_to_sleep("you ended the conversation")
    assert not n.listen_mode.active and "  (listening: passive, you ended the conversation)" in n.logs


class StopLoop(Exception):
    pass


class Events:
    def __init__(self, items):
        self.items = deque(items)

    def get(self, timeout=None):
        if not self.items:
            raise StopLoop()
        return self.items.popleft()

    def put(self, x):
        self.items.append(x)

    def empty(self):
        return not self.items


def utterance(text):
    done = threading.Event()
    done.set()
    return ("speech", None, False, {"done": done, "text": text})


def loop_nova(tmp_path, mode, said, monkeypatch):
    n = a_nova(tmp_path, mode)
    n.events = Events([utterance(t) for t in said])
    n.listener.start = lambda: None
    n.proactive, n._later, n._live_armed, n._kb_checked = None, [], False, float("inf")
    n.other_listener = lambda: ""                           # never the real microphone's users
    n._live_retry_at = float("inf")                         # the wake word re-arms live mode: never runs here
    n.brain.keep_warm = lambda: None
    n.clockwork = Clockwork()                               # never started: no scheduled job runs here
    n.context_block = lambda shot: [{"type": "text", "text": "[context]"}]
    n._front_view = lambda: None
    n._pre, n.voiceid, n.started_awake, n.recent_said, n._said_at = None, None, False, deque(), 0.0
    n.unfinished, n.stop_note, n.fresh_session = "", None, False
    n._passed, n._turn_start = deque(maxlen=50), 0
    n.activity = SimpleNamespace(recent=lambda *a: "")
    n.follow_up_s = lambda: 180.0
    n.companion = None
    n.interrupt, n.hush = threading.Event(), threading.Event()
    n.brain.recipes = SimpleNamespace(match=lambda q: None)
    n.brain.start_recording = n.brain.compact_now_if_ready = lambda *a: None
    n.brain.computer = SimpleNamespace(target_display_id=lambda *a: None)
    n.converse_calls = []

    def converse(content, t_heard=None):
        n.converse_calls.append((content[-1]["text"], n.no_name))
        raise StopLoop()
    n.converse = converse
    decided = []

    def check(nova, text, awake, *a, **k):
        decided.append(text)
        return heard_gate.Verdict(True, 0.9, 1.0, "model")
    monkeypatch.setattr(heard_gate, "check", check)
    n.decided = decided
    return n


def test_in_active_mode_every_utterance_goes_to_the_brain_without_a_decision(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "active", ["what's a good name for a cat"], monkeypatch)
    with pytest.raises(StopLoop):
        n.run()
    assert n.decided == []                                    # no decision model call: no time, no money
    (text, no_name), = n.converse_calls
    assert text.endswith("said out loud: what's a good name for a cat") and no_name is False   # never "without your name"
    (tmp_path / "p").mkdir()
    p = loop_nova(tmp_path / "p", "passive", ["what's a good name for a cat"], monkeypatch)
    with pytest.raises(StopLoop):
        p.run()
    assert p.decided == ["what's a good name for a cat"]      # passive: the quick "is it for me?" check


def asleep_nova(tmp_path, monkeypatch, said, minutes=0.0):
    """Told to sleep, then these words."""
    n = loop_nova(tmp_path, "passive", said, monkeypatch)
    n.awake_until = time.time() + 60
    n.brain.sleep_requested, n.brain.sleep_minutes = True, minutes
    n.go_to_sleep()
    n.last_active = time.time()
    return n


def test_told_to_sleep_it_sleeps_until_it_is_called(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, ["for the next ten minutes?", "Go to sleep.", "what time is it", "Hey Nova, what time is it"])
    with pytest.raises(StopLoop):
        n.run()
    assert n.decided == []                                    # nothing left the Mac while it slept
    assert [t.rsplit(": ", 1)[-1] for t, _ in n.converse_calls] == ["what time is it"]
    assert not n.told_asleep()


@pytest.mark.parametrize("words, rest", [
    ("Wake up. Heynova, wake up.", "wake up."), ("wake up wake up hey Nova what time is it", "what time is it"),
    ("And then we left. Okay, Nova, open my mail", "open my mail"), ("Hey Nova.", ""), ("so I said hey no va, stop", "stop"),
    ("I think Nova is a good name", None), ("hey there, how are you", None), ("okay, now we go on", None), ("the supernova was bright", None),
    ("hi, no, over there", None)])
def test_its_name_is_heard_anywhere_in_the_words(words, rest):
    assert wake.called_in(words) == rest


@pytest.mark.parametrize("minutes", [0.0, 10.0])
def test_hey_nova_ends_any_sleep_wherever_it_is_in_the_sentence(tmp_path, monkeypatch, minutes):
    n = asleep_nova(tmp_path, monkeypatch, ["we could wake up early", "Wake up. Heynova, wake up."], minutes)
    with pytest.raises(StopLoop):
        n.run()
    assert [t.rsplit(": ", 1)[-1] for t, _ in n.converse_calls] == ["wake up."]
    assert "called you by name" in n.converse_calls[0][0]                 # else the model thinks it still sleeps
    assert n.decided == [] and not n.told_asleep() and not n.is_quiet()


def test_its_name_inside_dictated_text_does_not_wake_it(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, ["when I say hey Nova it should wake up", "Hey Nova, what time is it"], 10.0)
    n.other_listener = lambda: True
    with pytest.raises(StopLoop):
        n.run()
    assert [t.rsplit(": ", 1)[-1] for t, _ in n.converse_calls] == ["what time is it"]


def test_asleep_for_some_minutes_it_is_silent_too_and_then_as_before(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, ["hello there you"], minutes=10)
    assert n.told_asleep() and n.is_quiet() and 590 < n.quiet_until - time.time() <= 600
    n.quiet_until = n.asleep_until = time.time() - 1          # ten minutes later: the usual check decides again
    with pytest.raises(StopLoop):
        n.run()
    assert n.decided == ["hello there you"]
    m = asleep_nova(tmp_path, monkeypatch, [], minutes=10)
    m.called()
    assert not m.told_asleep() and not m.is_quiet()
    m.quiet_for(None)                                         # quiet until told is not ended by its name
    m.called()
    assert m.is_quiet()


def test_after_a_reminder_rings_in_its_sleep_only_its_name_wakes_it(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, ["The kettle is boiling.", "Hey Nova, what time is it"])
    n.awake_until = time.time() + 30                     # whatever window something else opened
    with pytest.raises(StopLoop):
        n.run()
    assert [t.rsplit(": ", 1)[-1] for t, _ in n.converse_calls] == ["what time is it"]



def test_woken_by_its_name_alone_the_next_words_are_for_it(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, ["Nova.", "Open my mail and find the flight booking"])
    n.ack = None                                          # no wake sound in this test
    with pytest.raises(StopLoop):
        n.run()
    said = [t for t, _ in n.converse_calls]
    assert len(said) == 1 and "called you by name" in said[0] and "without your name" not in said[0]

def test_the_end_of_the_sentence_that_sent_it_to_sleep_counts_and_does_not_wake_it(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, ["Can you go to sleep for the next ten minutes?"])
    n.events.items[0][3]["utt"] = 7
    n._ahead = {"utt": 7, "text": "Can you go to sleep", "named": False, "ptt": False, "ran": True, "settled": False, "parts": []}
    got = []

    def converse(content, t_heard=None):
        got.extend(b["text"] for b in content)
        n.brain.sleep_requested, n.brain.sleep_minutes = True, 10.0      # what the tool does
    n.converse = converse
    n.brain.finish_recording = lambda ok: None
    n.brain.compactor = SimpleNamespace(maybe_start=lambda h: None)
    n.brain.fresh_requested = False
    with pytest.raises(StopLoop):
        n.run()
    assert got[-1].endswith("for the next ten minutes?") and any("You went to sleep on the first part" in t for t in got)
    assert n.decided == [] and n.told_asleep() and n.is_quiet() and n.states[-1] == "sleeping"


# ----------------------------------------------------------------------------- what the user sees
def test_the_overlay_shows_active_mode(tmp_path):
    ov = overlay_client.Overlay(enabled=False)
    ov._alive = True
    ov.mode("active")
    ov.mode("bogus")
    assert list(ov._queue) == [{"mode": "active"}]
    assert nova_overlay.clean_message({"mode": "active"}) == {"mode": "active"}
    assert nova_overlay.clean_message({"mode": "everything"}) is None
    overlay_state.NullOverlay().mode("active")                # never raises without an overlay
    got = []
    tap = overlay_state.StateTap(SimpleNamespace(mode=got.append, state=lambda s: None), lambda s: None)
    tap.mode("passive")
    assert got == ["passive"]
    from pathlib import Path
    html = (Path(nova_overlay.__file__).parent / "nova.html").read_text()
    assert 'id="modeRing"' in html and 'msg.mode === "active"' in html
    n = a_nova(tmp_path)
    n.listen_mode.set("active", "by voice")
    assert n.modes == ["active"]


# ----------------------------------------------------------------------------- the Settings window and setup
def test_settings_window_records_and_shows_a_modifier_on_its_own(tmp_path, monkeypatch):
    from novakit.ui import backend
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    b = backend.Backend(None, None, None, Settings(tmp_path / "s.json"), data_dir_path=tmp_path)
    items = {it["key"]: it for g in b.prefs()["groups"] for it in g["items"]}
    talk = items["hotkeys.talk"]
    assert talk["kind"] == "shortcut" and talk["display"] == "Right ⌥" and talk["solo"] is True
    assert items["listening.mode"]["kind"] == "select" and items["listening.mode"]["group"] == "voice"
    r = b.update_prefs({"set": {"hotkeys.talk": {"js": {"code": "MetaRight"}}}})
    assert r["changed"] and b._prefs_store().get()["hotkeys"]["talk"] == "rightcmd"
    r = b.update_prefs({"set": {"hotkeys.talk": {"js": {"code": "ShiftLeft"}}}})
    assert not r["ok"] and r["message"].startswith("Shift on its own")
    r = b.update_prefs({"set": {"hotkeys.talk": {"js": {"code": "Escape"}}}})
    assert not r["ok"] and r["cancelled"]
    r = b.update_prefs({"set": {"hotkeys.talk": {"js": {"code": "Space", "ctrlKey": True, "shiftKey": True}}}})
    assert r["changed"] and b._prefs_store().get()["hotkeys"]["talk"] == "control+shift+space"
    assert b.hints()["talk"] == "⌃⇧Space" and b.hints()["talk_solo"] is False


@pytest.mark.parametrize("quiet, asleep", [(0.3, True), (0.05, False)])
def test_left_alone_when_there_is_nothing_to_answer_and_it_sounds_like_that(tmp_path, monkeypatch, quiet, asleep):
    n = loop_nova(tmp_path, "passive", ["Stop listening."], monkeypatch)
    n.awake_until = time.time() + 60
    p = dict.fromkeys(orders.NAMES, 0.0) | {"quiet": quiet, "sleep": 0.1, "other": 0.6 - quiet}
    n.order = lambda text, during=False: orders.Order(p)
    n.converse = lambda content, t_heard=None: "silent"
    n.brain.finish_recording = lambda ok: None
    n.brain.compactor = SimpleNamespace(maybe_start=lambda h: None)
    n.brain.fresh_requested = False
    with pytest.raises(StopLoop):
        n.run()
    assert n.told_asleep() is asleep


# ------------------------------------------------- words that were not for Nova (20 Dec 2026: an evening of them, then silence)
def left_alone_nova(tmp_path, monkeypatch, said, replies):
    """Awake, with an earlier talk; replies: what converse gives for each request, written to the conversation as it does."""
    n = loop_nova(tmp_path, "passive", said, monkeypatch)
    n.awake_until = time.time() + 60
    n.brain.history = [{"role": "user", "content": [{"type": "text", "text": "hello"}]},
                       {"role": "assistant", "content": [{"type": "text", "text": "Hi."}]}]
    n.brain.finish_recording = lambda ok: None
    n.brain.compactor = SimpleNamespace(maybe_start=lambda h: None)
    n.brain.fresh_requested = False
    n.asked, left = [], list(replies)

    def converse(content, t_heard=None):
        n.asked.append([b["text"] for b in content])
        n._turn_start = len(n.brain.history)
        n.brain.history.append({"role": "user", "content": content})
        r = left.pop(0)
        if r == "silent after a tool":
            n.brain.history.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]})
        n.brain.history.append({"role": "assistant", "content": [{"type": "text", "text": "[silent]" if r else "Yes."}]})
        return "silent" if r else None
    n.converse = converse
    return n


def test_words_that_were_not_for_nova_do_not_stay_in_the_conversation(tmp_path, monkeypatch):
    n = left_alone_nova(tmp_path, monkeypatch, ["well I never", "that was some match", "do you remember Maya"], ["silent", "silent", None])
    n.fresh_session = True
    with pytest.raises(StopLoop):
        n.run()
    assert len(n.brain.history) == 4 and "[silent]" not in str(n.brain.history)
    assert not any("not for you" in t for t in n.asked[0])
    note, words = n.asked[2][-2:]                              # the next request still knows what came right before it
    assert '"well I never"; "that was some match"' in note and words.endswith("do you remember Maya")
    assert not n._passed                                       # told once


def test_talk_from_long_ago_is_not_mentioned(tmp_path, monkeypatch):
    n = left_alone_nova(tmp_path, monkeypatch, ["what time is it"], [None])
    n._passed.append((time.time() - nova_loop.PASSED_S - 1, "well I never"))
    with pytest.raises(StopLoop):
        n.run()
    assert "well I never" not in str(n.asked)


@pytest.mark.parametrize("stopped, reply", [(None, "silent after a tool"), ("stop", "silent")])
def test_a_silent_turn_stays_when_something_was_done_or_told_in_it(tmp_path, monkeypatch, stopped, reply):
    n = left_alone_nova(tmp_path, monkeypatch, ["leave it"], [reply])
    n.stop_note = stopped
    with pytest.raises(StopLoop):
        n.run()
    assert len(n.brain.history) > 2 and "leave it" in str(n.brain.history)


@pytest.mark.parametrize("words, without", [("do you remember her, Nova?", False), ("by the way, Noval, one thing", False),
                                            ("do you remember her?", True), ("it was in November, or over there", True)])
def test_its_name_later_in_the_sentence_is_never_called_missing(tmp_path, monkeypatch, words, without):
    n = left_alone_nova(tmp_path, monkeypatch, [words], [None])
    with pytest.raises(StopLoop):
        n.run()
    assert ("(without your name)" in n.asked[0][-1]) is without


def test_after_the_window_only_its_name_wakes_it_even_at_the_mac(tmp_path, monkeypatch):
    """A quiet while, or talk that was not for Nova, and the follow-up window ends: being at the Mac (mouse, keyboard) holds
    nothing open, so room talk never reaches the model without the name."""
    from novakit.hands import takeover
    monkeypatch.setattr(takeover, "idle_seconds", lambda: 1.0, raising=False)
    n = a_nova(tmp_path)
    n.last_active, n.awake_until = time.time() - 5 * 60, time.time() - 1
    n._nothing_heard()
    assert n.awake_until == 0 and n.states[-1] == "sleeping"


@pytest.mark.parametrize("words", ["No heinova", "now, heynova, one thing", "do you remember her, Nova?"])
def test_its_name_glued_to_the_greeting_is_its_name(words):
    from novakit.voice.listen.wake import names_it
    assert names_it(words)
