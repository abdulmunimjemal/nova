"""A login and approval handoff: a task that reaches a secret field or a system prompt pauses for the user and goes on
from the same state (fakes only: no screen, no input, no model)."""
import queue
from types import SimpleNamespace

from novakit.hands import act_keys, act_result, handoff, screen_run
from novakit.safety import judged
from tests.test_screen_port import FakeBrain

SECRET_EL = {"role": "AXTextField", "subrole": "AXSecureTextField"}
OTP_EL = {"role": "AXTextField", "autocomplete": "one-time-code"}
CARD_EL = {"role": "AXTextField", "autocomplete": "section-pay cc-number"}
PLAIN_EL = {"role": "AXTextField", "title": "Search"}
PROMPT = "com.apple.SecurityAgent"


def state(bundle="com.example.Browser", title="Sign in", secure=False, focused=None):
    return {"bundle": bundle, "title": title, "secure_input": secure, "focused": focused or {}}


def test_a_need_is_told_by_structure_not_by_names():
    refused = act_keys.PASSWORD_FIELD
    assert handoff.refused_need(state(focused=SECRET_EL), refused).kind == "password"
    assert handoff.refused_need(state(focused=OTP_EL), judged.PASSWORD_BLOCK).kind == "code"
    assert handoff.refused_need(state(focused=CARD_EL), refused).kind == "payment"
    assert handoff.refused_need(state(focused=PLAIN_EL), "clicked fine") is None       # no refusal, no pause
    assert handoff.refused_need(state(bundle=PROMPT), "").kind == "password"
    assert handoff.system_need(state(bundle="com.apple.UserNotificationCenter")).kind == "permission"
    assert handoff.system_need(state(bundle="com.apple.PassKit.PaymentAuthorizationUIExtension")).kind == "payment"
    assert handoff.system_need(state(bundle="com.example.Browser", title="Password")) is None   # a title is no signal


def test_the_wait_ends_when_the_field_is_left_the_prompt_goes_or_the_user_speaks():
    now = [0.0]
    h = handoff.Handoff(clock=lambda: now[0], patience=60)
    h.begin(handoff.Need("password"), state(secure=True, focused=SECRET_EL), "log in", 7, turn=3)
    assert h.finished(state(secure=True, focused=SECRET_EL), 3) == ""            # still typing
    assert h.finished(state(), 3) == "screen"                                     # the field is left
    assert h.finished(state(secure=True, focused=SECRET_EL), 4) == "spoke"        # their next words
    now[0] = 61
    assert h.finished(state(secure=True, focused=SECRET_EL), 3) == "timeout"
    h.begin(handoff.Need("permission", PROMPT), state(bundle=PROMPT), "open it", 7, turn=3)
    assert h.finished(state(bundle=PROMPT), 3) == "" and h.finished(state(), 3) == "screen"


def test_a_field_that_was_never_focused_does_not_end_the_wait_at_once():
    h = handoff.Handoff()
    h.begin(handoff.Need("password"), state(), "log in", 1, turn=1)               # refused by id, focus elsewhere
    assert h.finished(state(), 1) == ""
    assert h.finished(state(title="Welcome"), 1) == "screen"                      # the screen moved on


def test_resuming_hands_the_same_working_task_over_once():
    h = handoff.Handoff()
    h.begin(handoff.Need("code"), state(), "log in", 5, turn=1)
    assert h.holds(5) and h.holds(None) and not h.holds(6)
    h.end()
    assert h.adopt() == 5 and h.adopt() is None
    h.begin(handoff.Need("code"), state(), "log in", 5, turn=1)
    h.end(resume=False)
    assert h.adopt() is None


class Brain(FakeBrain):
    def __init__(self, tmp_path, refuse=None):
        super().__init__(tmp_path, screen_tasks__settle_s=0.0)
        self.screen = state(focused=SECRET_EL, secure=True)
        self.user_turns = 1
        self.refuse = refuse
        self.shown = []
        self.nova = SimpleNamespace(events=queue.Queue(), outbox=SimpleNamespace(show=lambda t, keep=False: self.shown.append(t)))
        self.fast = SimpleNamespace(see=lambda app="": "App: Browser | window: " + self.screen["title"] + "\ne1 Button 'Go'")

    def handoff_state(self):
        return dict(self.screen)

    def run_act(self, inp):
        self.acts.append(inp)
        if self.refuse:
            return act_result.ActResult("failed", self.refuse, "")
        return act_result.ActResult("done", "clicked", act_result.DONE, "App: Browser | window: Sign in")


TYPE = {"app": "Browser", "steps": [{"do": "type", "id": "e1", "text": "x"}]}


def test_a_refused_secret_field_pauses_the_task_and_keeps_it_open(tmp_path):
    b = Brain(tmp_path, refuse=act_keys.PASSWORD_FIELD)
    b.begin_run("log in to the shop")
    out = b.run_tool("act", TYPE)
    assert out.status == "needs_user" and "type your password yourself" in str(out) and b.shown == [handoff.LINES["password"]]
    assert b.handoff.pending["request"] == "log in to the shop"
    tid = b.run.work_task
    b.end_run()
    assert b.worktasks.active().id == tid and "waiting for the user: password" in b.worktasks.context()   # not closed as failed


def test_nothing_runs_while_it_waits_and_it_goes_on_when_the_user_speaks(tmp_path):
    b = Brain(tmp_path, refuse=act_keys.PASSWORD_FIELD)
    b.begin_run("log in")
    b.run_tool("act", TYPE)
    b.refuse, before = None, len(b.acts)
    again = b.run_tool("act", TYPE)
    assert again.status == "needs_user" and "Still waiting" in str(again) and len(b.acts) == before
    b.user_turns = 2                                                          # "carry on"
    fresh = b.run_tool("act", TYPE)
    assert fresh.status == "not_run" and "Plan again" in str(fresh) and "e1 Button 'Go'" in str(fresh)
    assert b.handoff.pending is None and len(b.acts) == before                # the old steps were not replayed blind
    assert b.run_tool("act", TYPE).ok                                         # and the next batch runs


def test_the_screen_moving_on_starts_the_same_task_again_by_itself(tmp_path):
    b = Brain(tmp_path, refuse=act_keys.PASSWORD_FIELD)
    b.begin_run("log in")
    b.run_tool("act", TYPE)
    tid = b.run.work_task
    b.end_run()
    b.handoff_tick()
    assert b.nova.events.empty()                                              # the user is still typing
    b.screen = state(title="Your account")                                    # the field is left, the page changed
    b.handoff_tick()
    name, text, _at = b.nova.events.get_nowait()
    assert name == "handoff_done" and "log in" in text and "window: Your account" in text and b.handoff.pending is None
    b.begin_run(text)
    b.refuse = None
    b.run_tool("act", {"app": "Browser", "steps": [{"do": "click", "id": "e1"}]})
    assert b.run.work_task == tid                                             # the same working task goes on


def test_a_system_prompt_in_front_pauses_before_any_step_runs(tmp_path):
    b = Brain(tmp_path)
    b.screen = state(bundle="com.apple.UserNotificationCenter", title="")
    b.begin_run("share my screen")
    out = b.run_tool("act", TYPE)
    assert out.status == "needs_user" and "permission prompt" in str(out) and not b.acts
    b.end_run()
    b.screen = state()
    b.handoff_tick()
    assert b.nova.events.get_nowait()[0] == "handoff_done"


def test_what_the_user_enters_is_never_in_the_note_the_log_or_the_task(tmp_path):
    b = Brain(tmp_path, refuse=act_keys.PASSWORD_FIELD)
    b.begin_run("log in")
    steps = {"app": "Browser", "steps": [{"do": "type", "id": "e1", "text": "hunter2-secret"}]}
    out = b.run_tool("act", steps)
    assert "hunter2" not in str(out) and "hunter2" not in repr(b.handoff.pending)
    b.end_run()
    assert "hunter2" not in b.worktasks.context()


def test_the_loop_resumes_with_the_event_and_the_pause_is_declared():
    assert "needs_user" in act_result.STATUSES and screen_run.handoff_mod is handoff
    import inspect
    from novakit.app import loop
    assert "handoff_done" in inspect.getsource(loop)
