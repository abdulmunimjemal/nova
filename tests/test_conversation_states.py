"""Listening and conversation states: what Nova shows is what it does, and a stop, a sleep or a pause holds.
The real mixins with test_talk_key's fakes: no microphone, helper, model or Mac state."""
import queue
import threading
import time
from types import SimpleNamespace

import pytest

from novakit.speech.gate import Say, SayKind
from tests.test_talk_key import Events, StopLoop, asleep_nova, loop_nova, utterance


def run(n, *events):
    n.events = Events(events)
    with pytest.raises(StopLoop):
        n.run()


def done_turn(n):
    n.brain.finish_recording = lambda *a: None
    n.brain.compactor = SimpleNamespace(maybe_start=lambda h: None)
    n.brain.fresh_requested = False
    return SimpleNamespace(query="q", tail=False, chatting=False, order=None, awake=True)


def said_while_busy(n, text):
    done = threading.Event()
    done.set()
    n._side_speech(None, {"done": done, "text": text})


def test_nothing_is_silent_after_a_finished_stop(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    heard = []
    n._say = lambda text: heard.append((text, n.interrupt.is_set() or n.hush.is_set()))
    n.halt("stop", "stop")
    n.hush.set()                                            # and they had talked over it
    run(n, ("offer", Say("Time is up.", SayKind.TIMER, asked=True)))
    assert heard == [("Time is up.", False)]


def test_the_rest_of_a_stop_over_nova_is_answered_aloud(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    at_reply = []

    def converse(content, t_heard=None):
        at_reply.append(n.interrupt.is_set())
        raise StopLoop()
    n.awake_until = time.time() + 60
    monkeypatch.setattr(n, "_done_without_model", lambda h, c: at_reply.append(n.interrupt.is_set()) or False)
    n.converse = converse
    ev = utterance("Stop, open Safari instead.")
    run(n, (ev[0], ev[1], True, ev[3]))
    assert at_reply[0] is False                             # an instant reply to it would be heard


def test_the_mic_button_ends_a_sleep(tmp_path, monkeypatch):
    from novakit.ui import box
    n = asleep_nova(tmp_path, monkeypatch, [], minutes=30)
    n.ack = None
    assert box.listen(n, True)["awake"]
    assert not n.told_asleep() and not n.is_quiet()
    run(n, utterance("what time is it"))
    assert len(n.converse_calls) == 1


def test_listen_to_everything_ends_a_silence_and_a_sleep(tmp_path, monkeypatch):
    n = asleep_nova(tmp_path, monkeypatch, [], minutes=30)
    n._talk_tap()
    assert n.listening_active() and not n.is_quiet()
    run(n, utterance("what time is it"))
    assert len(n.converse_calls) == 1
    n._talk_tap()
    assert not n.told_asleep()


def test_only_when_you_call_me_closes_the_window(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    n._talk_tap()
    n._talk_tap()
    assert n.awake_until == 0 and not n.listener.show_level
    n.paused = True
    assert not n._cmd_listen_mode({"mode": "active"})["ok"] and not n.listening_active()


@pytest.mark.parametrize("state", [{"paused": True}, {"call_app": "zoom.us"}, {"asleep_until": float("inf")},
                                   {"quiet_until": float("inf")}, {"awake_until": 0.0},
                                   {"quiet_hours_now": lambda: True}])
def test_no_hello_when_nova_should_not_speak(tmp_path, monkeypatch, state):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    n.hello, n.awake_until, n.quiet_hours_now = "HELLO", time.time() + 60, lambda: False
    for k, v in state.items():
        setattr(n, k, v)
    before = n.awake_until
    n._welcome_back()
    assert n.audio.played == [] and n.awake_until == before


def test_hello_while_awake_opens_no_new_window(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    n.hello, n.awake_until, n.quiet_hours_now = "HELLO", time.time() + 5, lambda: False    # whatever the hour
    before = n.awake_until
    n._welcome_back()
    assert n.audio.played == ["HELLO"] and n.awake_until == before


def in_a_call(n):
    n.meetings, n._mode_before_call, n.call_app = None, None, ""
    n._on_call_start("zoom.us")


def test_go_to_sleep_in_a_call_holds_after_it(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "active", [], monkeypatch)
    in_a_call(n)
    n.brain.sleep_requested = True
    n.go_to_sleep()
    n._on_call_end()
    assert not n.listening_active() and n.told_asleep()


def test_after_a_call_listening_is_as_before_and_a_silence_stays(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "active", [], monkeypatch)
    in_a_call(n)
    n.go_to_sleep()                                        # the window closing in the call is no order
    n.quiet_for(30)
    n._on_call_end()
    assert n.listening_active() and n.is_quiet()


def test_words_said_with_a_mid_task_stop_become_the_next_request(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    h = done_turn(n)
    n.busy = True
    n.injected = ["and email it to Sam"]                    # for the task that is stopped
    said_while_busy(n, "Stop, open Safari instead.")
    assert n.take_injected() == []                          # the stopped task reads none of it
    n.busy, n.events = False, queue.Queue()
    n._after_turn(h, "interrupted")
    n.between_events()
    assert n.events.get_nowait()[3]["text"] == "Stop, open Safari instead."


def test_go_to_sleep_in_a_turn_nobody_spoke_sleeps_now(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    n.converse = lambda content: n.halt("go to sleep", "sleep")        # said while a handed-off task ran
    run(n, ("handoff_done", "go on"))
    assert n.told_asleep() and not n.brain.sleep_requested and n.states[-1] == "sleeping"


def test_paused_words_add_nothing_to_a_task_and_its_end_shows_sleeping(tmp_path, monkeypatch):
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    h = done_turn(n)
    n.busy = True
    n._cmd_pause_listening({})
    said_while_busy(n, "Hey Nova, also email Sam")
    said_while_busy(n, "Stop, open Safari instead.")
    assert n.injected == [] and n.interrupt.is_set()        # a stop still stops
    n.busy = False
    n._after_turn(h, None)
    assert n.states[-1] == "sleeping" and n.awake_until == 0
    n.after_own_words()
    assert n.states[-1] == "sleeping" and n.awake_until == 0


class Session:
    def __init__(self):
        self.closed, self.why = threading.Event(), ""

    def stop(self, why):
        self.why = self.why or why
        self.closed.set()


def test_live_mode_keeps_to_pause(tmp_path, monkeypatch):
    from novakit.app import loop
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    started = []
    monkeypatch.setattr(loop, "live_mod", SimpleNamespace(enabled=lambda s: True))
    n.run_live = lambda: started.append(1) or "ended"
    n._live_armed, n._live_retry_at, n.paused, n.events = True, 0.0, True, queue.Queue()
    n._live_when_due()
    assert started == []
    n.paused, n.live_session = False, Session()
    n._cmd_pause_listening({})
    assert n.live_session.closed.is_set() and not n._live_armed


def test_a_live_session_makes_way_for_what_is_due(tmp_path, monkeypatch):
    from novakit.app import loop
    n = loop_nova(tmp_path, "passive", [], monkeypatch)
    n.events, n._live_armed = queue.Queue(), True
    n.listener.suspend = n.listener.resume = lambda: None

    def live(nova, log):
        nova.live_session = Session()
        nova.events.put(("offer", Say("Time is up.", SayKind.TIMER, asked=True)))
        nova.live_session.closed.wait(3)
        return nova.live_session.why
    monkeypatch.setattr(loop, "live_mod", SimpleNamespace(run=live))
    assert n.run_live() == loop.LIVE_DUE and n._live_armed
