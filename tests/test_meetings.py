"""Calls: spotted from which apps record the microphone (a fake reader here; nothing opens a device), and the
settings, all changeable by voice."""
import json
from datetime import datetime
from types import SimpleNamespace as NS

from novakit.assistant.meeting.calls import Calls, event_now
from novakit.core.store import Store
from novakit.platform import mic_users
from novakit.settings import VALID_KEYS, Settings, _validate
from novakit.settings import meetings as ms
from novakit.voice.listen import meeting


def _watch(reads, cfg=None, judge=lambda app: False):
    events, seq = [], iter(reads)
    w = meeting.MeetingWatch({"meetings": dict(ms.DEFAULTS["meetings"], **(cfg or {}))},
                             on_start=lambda a, sure: events.append(("start", a, sure)), on_end=lambda: events.append("end"),
                             own_pids=lambda: {42}, judge=judge, read=lambda: next(seq), log=lambda *_: None)
    return w, events


TEAMS = [{"pid": 7, "app": "Microsoft Teams"}, {"pid": 9, "app": "corespeechd"}]


def test_a_call_starts_after_two_looks_and_ends_after_a_quiet_gap():
    w, ev = _watch([TEAMS, TEAMS, [], [], []], {"apps": "Microsoft Teams"})
    w.step(0)
    assert ev == []                          # one look is not enough
    w.step(2)
    assert ev == [("start", "Microsoft Teams", True)] and w.in_call
    w.step(4)
    w.step(10)
    assert w.in_call                          # a short gap does not end it
    w.step(20)
    assert ev[-1] == "end" and not w.in_call


def test_system_services_and_nova_itself_never_count():
    w, ev = _watch([[{"pid": 9, "app": "corespeechd"}, {"pid": 42, "app": "Google Chrome", "plays": True}]] * 3, judge=lambda app: True)
    for t in (0, 2, 4):
        w.step(t)
    assert ev == []


def test_turned_off_by_setting():
    w, ev = _watch([TEAMS] * 3, {"enabled": False, "apps": "Microsoft Teams"})
    for t in (0, 2, 4):
        w.step(t)
    assert ev == []


NEW_APP = [{"pid": 7, "app": "Huddly", "plays": True}]


def test_any_app_is_judged_once_it_has_held_the_microphone():
    asked = []
    w, ev = _watch([NEW_APP] * 5, judge=lambda app: asked.append(app) or True)
    for t in (0, 2):
        w.step(t)
    assert asked == [] and ev == []
    for t in (4, 6, 8):
        w.step(t)
    assert asked == ["Huddly"] and ev == [("start", "Huddly", True)]


def test_a_no_of_the_judge_is_asked_again_but_not_every_look():
    """20 Dec: a call was judged "not a call" once, at its start, and stayed that for the whole call."""
    answers, asked = iter([False, True]), []
    w, ev = _watch([NEW_APP] * 5, judge=lambda app: asked.append(1) or next(answers))
    for t in (0, meeting.HELD_S, 10, 20):
        w.step(t)
    assert len(asked) == 1 and ev == []
    w.step(meeting.HELD_S + meeting.AGAIN_S)
    assert len(asked) == 2 and ev == [("start", "Huddly", True)]


def test_what_cannot_be_judged_is_asked_and_a_no_ends_it():
    w, ev = _watch([NEW_APP] * 6, judge=lambda app: None)
    for t in (0, 2, 4):
        w.step(t)
    assert ev == [("start", "Huddly", False)]
    w.not_a_call("Huddly")
    for t in (6, 8, 10):
        w.step(t)
    assert ev[1:] == ["end"]


def test_dictation_and_ignored_apps_are_no_calls():
    dictation = [{"pid": 7, "app": "Scribe"}]                        # records, and plays nothing
    w, ev = _watch([dictation] * 4 + [NEW_APP] * 4, {"ignore_apps": "Huddly"}, judge=lambda app: True)
    for t in range(0, 16, 2):
        w.step(t)
    assert ev == []


def calls(tmp_path, titles, yes=None):
    asked = []

    def choose(state, questions):
        asked.append(state)
        return yes is not None and NS(wait=lambda s: {"call": {"Yes": yes, "No": 1 - yes}})
    return Calls(Store(tmp_path / "n.db"), choose, lambda app: titles), asked


def test_the_answer_about_an_app_is_remembered(tmp_path):
    for yes, want in ((0.9, True), (0.2, False), (0.6, None), (None, None)):
        assert calls(tmp_path, ["A window"], yes)[0].judge("Huddly") is want
    c, asked = calls(tmp_path, ["Room 4"], 0.6)
    c.remember("Huddly", True)
    assert c.judge("Huddly") is True and asked == []               # the same window: no question
    c.titles = lambda app: ["Room 5"]
    c.judge("Huddly")
    assert 'with the window "Room 4", the user said this was a call' in asked[0]


def test_two_events_at_once_are_not_guessed():
    def ev(title, start, **more):
        return {"title": title, "start": f"2026-12-19T{start}:00", "end": f"2026-12-19T{start[:2]}:55:00", "attendees": ["Sam", "Maya"], **more}
    now = datetime(2026, 12, 19, 10, 5).timestamp()
    plan, sync = ev("Website plan", "10:00"), ev("Weekly sync", "10:00")
    assert event_now([plan, ev("Lunch", "12:00")], now, []) == plan
    assert event_now([plan, {**plan, "account": "other"}], now, [])["title"] == "Website plan"
    assert event_now([plan, sync], now, ["Meeting"]) is None
    assert event_now([plan, sync], now, ["Weekly sync | Huddly"]) == sync
    assert event_now([ev("Website plan", "10:10")], now, []) and event_now([ev("Website plan", "10:30")], now, []) is None
    assert event_now([{**plan, "my_response": "declined"}, {**plan, "attendees": ["Sam"]}], now, []) is None


def test_app_names_from_paths():
    assert mic_users.app_of_path("/Applications/Microsoft Teams.app/Contents/Helpers/Microsoft Teams ModuleHost.app"
                                 "/Contents/MacOS/Microsoft Teams ModuleHost") == "Microsoft Teams"
    assert mic_users.app_of_path("/System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd") == "corespeechd"


def test_settings_are_voice_changeable():
    for key, value in {"assist": "notes_only", "auto_help": "many", "length": "short", "my_words": "never", "store": "nothing",
                       "keep_transcript_days": "14", "max_cost_usd": "0.5", "read_shared_screen": "off", "about_me": "I lead QA",
                       "ignore_apps": "Loom"}.items():
        assert f"meetings.{key}" in VALID_KEYS
        clean, err = _validate(f"meetings.{key}", value)
        assert err is None and clean in (value, 14, 0.5, False)
    assert _validate("meetings.assist", "perhaps")[1] == "meetings.assist must be one of: ask, always, notes_only or off."
    assert _validate("meetings.apps", "zoom.us, Microsoft Teams.app") == ("zoom.us, Microsoft Teams", None)
    assert _validate("meetings.apps", "rm -rf /; x")[1]
    assert ms.config({})["assist"] == "ask" and ms.config({})["apps"] == []


def test_the_old_number_of_cards_moves_to_the_new_name(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text('{"meetings": {"cards": "many", "assist": "always"}}')
    assert ms.config(Settings(f))["auto_help"] == "many"
    f.write_text('{"meetings": {"cards": "many", "auto_help": "off"}}')
    assert ms.config(Settings(f))["auto_help"] == "off"


def test_the_old_list_of_call_apps_gives_way_to_judging(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"meetings": {"apps": ms.OLD_APPS}}))
    assert ms.config(Settings(f))["apps"] == []
    f.write_text(json.dumps({"meetings": {"apps": "Huddly"}}))
    assert ms.config(Settings(f))["apps"] == ["huddly"]


def test_the_three_meeting_shortcuts_are_free():
    from novakit.settings import DEFAULTS
    from novakit.voice.listen import hotkeys
    hk = DEFAULTS["hotkeys"]
    for slot in hotkeys.MEETING_SLOTS:
        assert hotkeys.check(slot, hk[slot], hk)[1:] == (None, None)
    assert hotkeys.check("meeting_say", hk["open"], hk)[1]


def test_nova_in_a_call_is_silent_and_needs_its_name(monkeypatch):
    from types import SimpleNamespace
    from novakit.app.runtime import Nova
    from novakit.voice.listen import listen_mode
    n = Nova.__new__(Nova)
    st = {"meetings": dict(ms.DEFAULTS["meetings"]), "stay_awake_min": 3, "quiet_hours": ["03:00", "03:01"]}
    n.brain = SimpleNamespace(settings=SimpleNamespace(get=lambda: st))
    mode = {"m": listen_mode.ACTIVE}
    n.listen_mode = type("LM", (), {"active": property(lambda s: mode["m"] == listen_mode.ACTIVE),
                                    "set": lambda s, m, how, source="": mode.update(m=m)})()
    n.mic_turn = SimpleNamespace(app="", ours=False)
    n.overlay = SimpleNamespace(caption=lambda t: None)
    n.ui_state, n.awake_until, n.call_app, n._mode_before_call = "listening", 9e9, "", None
    n._publish_state = lambda s: None
    n._settings = lambda: st
    assert n.follow_up_s() == 180
    n._on_call_start("Microsoft Teams")
    assert mode["m"] == listen_mode.PASSIVE and n.awake_until == 0
    assert n.follow_up_s() == 0 and n.quiet_for_call() and not n.replies_on() and n.in_quiet_hours()
    n._on_call_end()
    assert mode["m"] == listen_mode.ACTIVE and not n.quiet_for_call()
    n.mic_turn.app = "Some Recorder"                  # judged a call or not: never spoken into what it records
    assert n.quiet_for_call()
    n.mic_turn.ours = True                            # a recording Nova started for them: it may talk
    assert not n.quiet_for_call()
    n.mic_turn.ours = False
    st["meetings"]["speak"] = True
    n.call_app = "zoom.us"
    assert not n.quiet_for_call()


def test_only_a_window_that_surely_is_the_call_is_read(tmp_path):
    c, asked = calls(tmp_path, [])
    c.choose = lambda state, q: asked.append(state) or NS(wait=lambda s: {"window": {"Yes": 0.9 if "Room" in state else 0.5}})
    assert c.in_window("Browser", "Room 5") and c.in_window("Browser", "Room 5") and len(asked) == 1
    assert not c.in_window("Browser", "My bank") and not c.in_window("Browser", "")
    c.choose = lambda state, q: None
    assert not c.in_window("Browser", "Room 6")
