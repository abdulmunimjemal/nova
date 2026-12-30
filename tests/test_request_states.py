"""What ends a waiting request: stop, sleep, a new request, time (fakes only: no screen, no input, no model)."""
import queue
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from novakit.app import commands, loop
from novakit.app.ahead import AheadMixin
from novakit.app.commands import CommandsMixin
from novakit.app.conversation import ConversationMixin
from novakit.app.hear import HearMixin
from novakit.app.loop import Heard, LoopMixin
from novakit.assistant import schedule as S
from novakit.brain.safety_glue import SafetyGlueMixin
from novakit.core.store import Store
from novakit.core.types import Origin, Turn
from novakit.hands import handoff as H
from novakit.hands import wire as handswire
from novakit.hands.acting import BrainHandsMixin
from novakit.hands.screen_run_handoff import ScreenRunHandoff
from novakit.integrations import delegate_run
from novakit.safety.approvals import Approvals
from novakit.speech import outbox
from novakit.ui.companion_wiring import Wiring


class Guide:
    running, answer = False, "Guiding 1 steps."

    def start(self, *a, **k):
        self.running = self.running or not self.answer.startswith("Error")
        return self.answer

    def status(self):
        return {"running": self.running}

    def stop(self):
        self.running = False
        return {}


class Brain(SafetyGlueMixin, BrainHandsMixin, ScreenRunHandoff):
    def __init__(self):
        self.said, self.user_turns, self.approvals, self.history = [], 0, Approvals(), []
        self.turn, self.run, self.guide, self.fast = Turn(Origin.VOICE), None, Guide(), SimpleNamespace(mode="drive")
        self.pending_drafts, self.sleep_requested, self.handoff = {}, False, H.Handoff()
        self.archive = lambda *a: None
        self.hearing = SimpleNamespace(apply=lambda t: t)
        self.worktasks = SimpleNamespace(note=lambda *a: None)
        self.wiring = Wiring.__new__(Wiring)
        self.wiring.brain, self.wiring.drawer = self, None
        self.screen = {"bundle": "browser", "title": "Sign in", "secure_input": True}
        self.private_view = lambda v: v

    def handoff_state(self):
        return dict(self.screen)


class Nova(LoopMixin, ConversationMixin, CommandsMixin, AheadMixin, HearMixin):
    def __init__(self):
        self.brain = Brain()
        self.states, self.recent_said, self.injected, self.typed = [], [], [], []
        self.interrupt, self.events, self.side_q = threading.Event(), queue.Queue(), queue.Queue()
        self.audio = SimpleNamespace(speaking=False, flush=lambda: None)
        self.hush = threading.Event()
        self.shown = []
        self.overlay = SimpleNamespace(state=self.states.append, caption=lambda t: None,
                                       show=lambda: self.shown.append(True))
        self.listener = SimpleNamespace(show_level=False, in_speech=False)
        self.companion, self.busy, self.call_app, self.voiceid = None, False, "", None
        self.awake_until = self.last_active = 0.0
        self.inject_lock = threading.Lock()
        self.brain.nova = self
        self.brain.fast.see = lambda a: ""
        self.follow_up_s = lambda: 8
        self.listening_active = lambda: False
        self._say = self.typed.append
        self._remember_instant = lambda *a: None


def heard(text, **spec):
    h = Heard(None, False, spec)
    h.text, h.awake = text, True
    return h


def waiting(n):
    """A question, a go-ahead, a guide, a task paused at a password and a draft, all waiting."""
    b = n.brain
    b.note_user_turn("send it")
    b.give_go_ahead("all of it")
    b.approvals.ask("action:send", "it sends", b.user_turns)
    b.run_guide({"action": "start", "quiet": True, "steps": [{"id": "w1"}]})
    b.handoff.begin(H.Need("password"), b.screen, "buy the ticket", None, b.user_turns)
    b.pending_drafts["d1"] = b.user_turns


def nothing_waits(n):
    b = n.brain
    return not (b.approvals.pending or b.go_ahead_until or b.guide.running or b.handoff.pending or b.pending_drafts)


# 1. stop while quiet -----------------------------------------------------------------------------------------
def test_a_stop_while_quiet_ends_everything_that_waits():
    n = Nova()
    waiting(n)
    job_stop = delegate_run.should_stop_for(n)
    time.sleep(0.01)
    assert not n._take_order(heard("Stop."))
    assert nothing_waits(n) and job_stop()
    n.brain.note_user_turn("yes", True)
    assert n.brain._take_yes(["action:send"]) is None


# 2. guide mode -----------------------------------------------------------------------------------------------
def test_a_failed_show_leaves_the_model_able_to_act():
    n = Nova()
    n.brain.guide.answer = "Error: step 1 (w9) is not on screen now."
    n.brain.note_user_turn("where is send")
    assert not n.show_control("w9", "where is send")
    assert n.brain.wiring.refuses("act", {}) is None and n.brain.wiring.refuses("open_app", {}) is None


def test_a_new_request_ends_a_running_guide():
    n = Nova()
    n.brain.note_user_turn("where is send")
    assert n.show_control("w9", "where is send") and n.brain.wiring.refuses("act", {})
    n.brain.note_user_turn("open Notes")
    assert not n.brain.guide.running and n.brain.wiring.refuses("act", {}) is None


def test_where_is_it_beside_a_task_does_not_disarm_the_task():
    n = Nova()
    n.brain.note_user_turn("fill in the form")
    n._picked = {"what": "On the screen: Button 'Help'"}
    assert not n.do_step(("show", "w1"), "where is help", beside=True)
    assert n.brain.wiring.refuses("act", {}) is None and not n.brain.guide.running


# 3. the task paused at a password ----------------------------------------------------------------------------
@pytest.mark.parametrize("what", ["stop", "sleep"])
def test_a_stopped_paused_task_never_resumes(what):
    n = Nova()
    b = n.brain
    b.handoff.begin(H.Need("password"), b.screen, "buy the ticket", None, 0)
    b.screen = {"bundle": "finder", "title": "Desktop"}
    b.handoff_tick()                                      # the resume is queued already
    queued = n.events.get_nowait()
    b.handoff.begin(H.Need("password"), {"bundle": "x", "secure_input": True}, "buy", None, 0)
    time.sleep(0.01)
    n.halt(what, what)
    b.handoff_tick()
    turns = []
    n.converse = turns.append
    n._not_speech(queued)
    assert n.events.empty() and not b.handoff.pending and turns == []


def test_the_wait_expires_even_after_other_talk_and_does_not_swallow_the_next_step():
    n = Nova()
    b = n.brain
    b.handoff.begin(H.Need("password"), b.screen, "buy the ticket", None, 0)
    b.handoff.clock = lambda: time.time() + 86400
    b.user_turns = 1
    b.screen = {"bundle": "notes", "title": "n"}
    assert b.handoff_gate({}) is None and not b.handoff.pending


# 4. a yes said over the question -----------------------------------------------------------------------------
def over_the_question(n, words, **spec):
    n.busy = True
    n.whose_voice = lambda *a: (False, None)
    n.order = lambda *a, **k: SimpleNamespace(halt=None, yes=words.startswith("yes"))
    n.side_step = lambda w: False
    n._side_speech(None, {"done": SimpleNamespace(wait=lambda t: True), "text": words, "ptt": True, **spec})


def asked(n):
    b = n.brain
    b.note_user_turn("send the mail")
    b.approvals.ask("action:send", "it sends", b.user_turns)
    n.recent_said, n._said_at = ["Shall I go ahead?"], time.time()


def test_a_yes_said_over_the_question_counts():
    n = Nova()
    asked(n)
    over_the_question(n, "yes go ahead")
    assert n.injected == ["yes go ahead"] and n.brain._take_yes(["action:send"]) == "action:send"


def test_the_return_key_answers_a_question_while_the_task_runs():
    n = Nova()
    asked(n)
    n.busy = True
    n._key_answer(True)
    _, audio, _, spec = n.side_q.get_nowait()
    n.whose_voice = lambda *a: (False, None)
    n.side_step = lambda w: False
    n._side_speech(audio, spec)
    assert n.events.empty() and n.brain._take_yes(["action:send"]) == "action:send"


def test_words_said_with_no_question_waiting_are_not_an_answer():
    n = Nova()
    n.brain.note_user_turn("tidy up")
    over_the_question(n, "yes also the desktop")
    assert n.brain.user_turns == 1


# 5. scheduled requests ---------------------------------------------------------------------------------------
class Clock:
    t = datetime(2026, 12, 20, 7, 0)

    def __call__(self):
        return self.t


@pytest.fixture
def deferred(tmp_path, monkeypatch):
    monkeypatch.setattr(outbox, "notify", lambda *a: None)
    monkeypatch.setattr(commands.proactive, "screen_is_on", lambda: True)
    clock = Clock()
    s = S.Schedules(Store(tmp_path / "nova.db"), lambda *a: None, clock=clock, zone=lambda: "Asia/Dubai")
    n = Nova()
    n.schedules, n._later, ran = s, [], []
    n.call = True
    n.quiet_for_call, n.quiet_hours_now, n.other_listener = lambda: n.call, lambda: False, lambda: ""
    n.context_block, n.converse = lambda shot: [], ran.append
    s.run_tool({"action": "add", "title": "Report", "do": "send the report", "dates": [{"at": "2026-12-20T07:30"}]})
    clock.t = datetime(2026, 12, 20, 7, 31)
    s.on_due = lambda i, at, words, kind: n.on_schedule(i, at, words, kind)
    s.tick()                                              # due during a call
    assert ran == [] and len(n._later) == 1
    n.call = False
    return n, s, clock, ran


def test_a_removed_request_never_runs(deferred):
    n, s, _, ran = deferred
    assert "Report" in s.run_tool({"action": "list"})
    s.run_tool({"action": "remove", "id": 1})
    n.on_schedule(*n._later.pop(0))
    assert ran == []


def test_a_waiting_request_is_kept_across_a_restart_and_runs_once(deferred):
    n, s, _, ran = deferred
    again = S.Schedules(s.store, lambda *a: None, clock=s.clock).deferred()
    assert [i["title"] for i, *_ in again] == ["Report"]
    n.on_schedule(*again[0])
    assert len(ran) == 1 and s.items() == [] and s.deferred() == []


def test_a_request_that_waited_too_long_is_dropped(deferred):
    n, s, clock, ran = deferred
    clock.t += timedelta(hours=10)
    n.on_schedule(*n._later.pop(0))
    assert ran == [] and s.items() == []


# 6. instant keys ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["guide", "dry_run"])
def test_instant_keys_keep_to_the_input_mode(mode, monkeypatch):
    monkeypatch.setattr(handswire, "wire", lambda brain: None)
    n = Nova()
    b, keys = n.brain, []
    b.fast.mode, b.settings = mode, SimpleNamespace(get=dict)
    b.computer, b.gate_instant = SimpleNamespace(key=keys.append), lambda *a: None
    done = n.run_instant(("key", "cmd+w", "closed the tab"), "close this tab")
    assert keys == [] and done is (mode == "dry_run")


# 7. the face -------------------------------------------------------------------------------------------------
def test_a_stop_rests_the_face():
    n = Nova()
    n.halt("stop", "stop")
    assert n.states[-1] == "sleeping"
    n.awake_until = time.time() + 60
    n.halt("stop", "stop")
    assert n.states[-1] == "listening"


def test_noise_while_working_keeps_the_working_face_and_paused_never_listens():
    n = Nova()
    n.busy, n.ui_state = True, "acting"
    n._barge_in()
    n.audio.speaking, n.ui_state = True, "speaking"
    n._barge_in()
    assert n.states == ["acting", "thinking"]
    n.busy, n.paused = False, True
    n._barge_in()
    assert n.states[-1] == "sleeping"


# 8. a turn of its own leaves the face at rest ----------------------------------------------------------------
@pytest.mark.parametrize("event", [("guide_done", {"status": "timeout"}), ("handoff_done", "go on"),
                                   ("mcp_task", {"id": 1, "text": "open Notes"})])
def test_a_turn_nobody_spoke_leaves_the_face_at_rest(event):
    n = Nova()
    n.converse = lambda content: n.overlay.state("speaking")
    n.quiet_for_call, n.quiet_hours_now, n.other_listener = lambda: False, lambda: False, lambda: ""
    n._not_speech(event)
    assert n.states[-2:] == ["speaking", "sleeping"]


def test_a_live_session_that_ends_leaves_the_face_at_rest(monkeypatch):
    n = Nova()
    n.listener.suspend = n.listener.resume = lambda: None
    monkeypatch.setattr(loop.live_mod, "run", lambda nova, log=None: n.overlay.state("speaking"))
    n.run_live()
    assert n.states[-1] == "sleeping"


# 9. calling her brings her back ------------------------------------------------------------------------------
def test_calling_nova_unhides_her():
    n = Nova()
    n.called()
    assert n.shown == [True]


# 10. resuming shows the face ---------------------------------------------------------------------------------
def test_resume_listening_publishes_the_face():
    n = Nova()
    n.paused = True
    n._cmd_resume_listening({})
    assert n.states == ["sleeping"]


# 11. a memory restart waits ----------------------------------------------------------------------------------
@pytest.mark.parametrize("meeting, talking", [("live", False), ("off", True)])
def test_a_memory_restart_waits_for_a_meeting_and_for_the_person_speaking(meeting, talking):
    n = Nova()
    n.quiet_for_call, n.other_listener = lambda: False, lambda: ""
    assert not n._busy_for_restart()
    n.meetings, n.listener.in_speech = SimpleNamespace(state=meeting), talking
    assert n._busy_for_restart()


def _preparing(stop_after_words: bool):
    import threading
    import time as _t
    from novakit.app.conversation import ConversationMixin

    class N(ConversationMixin):
        def __init__(self):
            self.interrupt, self.ran = threading.Event(), []

        def _converse(self, content, t_heard):
            self.ran.append(content)
            return "done"
    n = N()
    t_heard = _t.perf_counter() - 1.0                       # the words ended a second ago
    n.halted_at = _t.time() - (0.0 if stop_after_words else 5.0)
    n.interrupt.set()
    return n, n.converse("open my mail", t_heard)


def test_a_stop_pressed_while_a_request_is_prepared_keeps_it_from_starting():
    n, out = _preparing(stop_after_words=True)
    assert out is None and n.ran == [] and n.interrupt.is_set()


def test_a_stop_from_before_the_request_does_not_block_it():
    n, out = _preparing(stop_after_words=False)
    assert out == "done" and n.ran == ["open my mail"] and not n.interrupt.is_set()
