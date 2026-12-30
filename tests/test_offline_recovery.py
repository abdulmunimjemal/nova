"""After an internet outage the "offline" problem clears by itself (novakit/app/problems.py): any working call to
the same company clears it, and while it shows, a free TCP connection check clears it quietly. Key problems
stay until a call of their own kind works. No network: the connection check is a stand-in."""
import json
import queue
import threading
import time
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from novakit.app import problems as problems_mod
from novakit.speech.gate import Say, SayKind
from novakit.app import runtime as nova_runtime
from novakit.brain import brain as nova_brain
from novakit.brain.decide import decide
from novakit.brain.providers import keydoctor as kd, runtime_errors as rt
from novakit.ui import control
from novakit.ui.setup_keys import SetupKeys

OFFLINE = "I'm offline. Ask me again when the internet is back"


class Connect:
    """Stands in for runtime_errors.can_connect: records each (host, port) and answers `up`."""

    def __init__(self, up=False):
        self.up, self.calls = up, []

    def __call__(self, host, port, timeout=rt.PROBE_TIMEOUT_S):
        self.calls.append((host, port))
        return self.up


@pytest.fixture
def nova(monkeypatch):
    logs = []
    monkeypatch.setattr(problems_mod, "log", logs.append)
    monkeypatch.setattr(problems_mod, "notify", lambda *a: None)
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    n.overlay = SimpleNamespace(alarm=lambda first: None)
    n.events = queue.Queue()
    n._settings = lambda: {"provider": {"name": "anthropic"}}
    n.probe_every = 0.02
    n.probe_connect = Connect(up=False)
    n.logs = logs
    rt.TRACKER.listen(n.model_ok)
    yield n
    n.problem("brain", None)            # lets a probe thread of this test end
    n.problem("decide", None)
    wait_for(lambda: not n.__dict__.get("_probing"))


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def said(n):
    out = []
    while not n.events.empty():
        out.append(n.events.get_nowait())
    return [e for e in out if e[0] == "offer"]


def offline_brain(n, vendor="anthropic"):
    """The brain turn failed with a network error, set the way conversation.py does it."""
    rt.report(n, "brain", vendor, ConnectionError("could not reach the server: connection error"))


def probe_threads():
    return [t for t in threading.enumerate() if t.name == "offline-probe"]


def test_offline_then_a_decision_answer_clears_the_brain_problem(nova):
    """The reported case: after the outage only the decision model was asked (every utterance was 'not for me');
    its first answer now clears the brain's offline problem."""
    offline_brain(nova)
    assert nova._problems == {"brain": OFFLINE}
    assert said(nova) == [("offer", Say(OFFLINE + ".", SayKind.PROBLEM))]

    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: SimpleNamespace(content=[
        SimpleNamespace(text=json.dumps({"answers": [{"name": "for_me", "probability": 0.1}]}))])))
    d = decide.FastDecider(lambda: client, lambda: "m", vendor_fn=lambda: "anthropic")
    d.decide([decide.Question("for_me", "predicate", "Is this for Nova?")], "talking to a friend")

    assert nova._problems == {}
    assert said(nova) == []                                  # cleared quietly
    assert any("[fixed]" in line for line in nova.logs)


def test_a_success_with_another_company_leaves_the_problem(nova):
    offline_brain(nova, "anthropic")
    rt.TRACKER.succeeded("openai", "voice")
    assert nova._problems == {"brain": OFFLINE}


def test_a_brain_timeout_is_the_offline_problem_so_it_clears_too(nova):
    """The old generic 'I can't reach the model' after a timeout had nothing to clear it. A timeout is now the
    offline problem with its cause, as the turn hands it to problem()."""
    def stream(**kw):
        raise anthropic.APITimeoutError(request=httpx2.Request("POST", "https://openrouter.ai/api/v1"))
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    b.keys = SimpleNamespace(entries=[("openrouter", client)], client=client, label="openrouter",
                             rotate=lambda: None, vendor="openrouter")
    b.request_kwargs = lambda: dict(model="m", max_tokens=20, messages=[{"role": "user", "content": "hi"}])
    b.drop_web_search = lambda e: False
    b.nova = None
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    assert out.get_nowait() is None                          # nothing vague said: the problem says it once
    assert result["error"] == "network"
    assert result["problem"] == OFFLINE and result["cause"] == ("openrouter", kd.OFFLINE)

    nova.problem("brain", result["problem"], speak=True, cause=result["cause"])
    rt.TRACKER.succeeded("openrouter", "decide")
    assert nova._problems == {}


def test_offline_then_the_connection_check_clears_it_without_speech(nova):
    offline_brain(nova)
    said(nova)                                               # the outage itself was said once
    assert wait_for(lambda: len(nova.probe_connect.calls) >= 2)
    assert nova._problems == {"brain": OFFLINE}             # the host does not answer yet: it stays

    nova.probe_connect.up = True                             # the internet is back
    assert wait_for(lambda: nova._problems == {})
    assert nova.probe_connect.calls[-1] == ("api.anthropic.com", 443)
    assert said(nova) == []
    assert "  (back online)" in nova.logs
    assert wait_for(lambda: not nova.__dict__.get("_probing"))


def test_the_connection_check_uses_the_configured_base_url(nova):
    nova._settings = lambda: {"provider": {"name": "openrouter", "base_url": "https://gw.example.test:8443/v1"}}
    assert nova._probe_target("openrouter") == ("gw.example.test", 8443)
    assert nova._probe_target("anthropic") == ("api.anthropic.com", 443)
    assert nova._probe_target("gemini") == ("generativelanguage.googleapis.com", 443)
    assert rt.probe_target("openai") == ("api.openai.com", 443)
    assert rt.probe_target("someone-unknown") is None


def test_a_key_problem_is_not_cleared_by_the_connection_check(nova):
    rt.report(nova, "brain", "anthropic", d=kd.explain("anthropic", kd.BAD_KEY))
    rt.report(nova, "decide", "anthropic", ConnectionError("connection error"))
    key_text = nova._problems["brain"]
    nova.probe_connect.up = True
    assert wait_for(lambda: "decide" not in nova._problems)
    assert wait_for(lambda: not nova.__dict__.get("_probing"))     # no offline problem left: the check ends
    assert nova._problems == {"brain": key_text}

    rt.TRACKER.succeeded("anthropic", "decide")               # another kind of call: the brain's key stays
    assert nova._problems == {"brain": key_text}
    rt.TRACKER.succeeded("anthropic", "brain")                # the brain's own call works: now it clears
    assert nova._problems == {}


def test_the_connection_check_stops_when_the_problem_clears(nova):
    offline_brain(nova)
    assert wait_for(lambda: nova.probe_connect.calls)
    assert nova.__dict__.get("_probing") and probe_threads()
    nova.problem("brain", None)                               # a brain turn worked
    assert wait_for(lambda: not nova.__dict__.get("_probing"))
    n = len(nova.probe_connect.calls)
    time.sleep(0.1)
    assert len(nova.probe_connect.calls) == n                 # no more checks

    offline_brain(nova)                                       # the next outage starts it again
    assert wait_for(lambda: len(nova.probe_connect.calls) > n)


def test_no_connection_check_while_all_is_well(nova):
    before = len(probe_threads())
    rt.TRACKER.succeeded("anthropic", "brain")                # nothing to clear
    nova.problem("voice", "My cloud voice is not working, so I am using the voice on this Mac")   # not offline
    rt.report(nova, "brain", "anthropic", d=kd.explain("anthropic", kd.NO_CREDIT))              # not offline
    time.sleep(0.15)
    assert nova.probe_connect.calls == []
    assert not nova.__dict__.get("_probing") and len(probe_threads()) == before
    nova.problem("voice", None)


def spoken(n):
    out = []
    while not n.events.empty():
        ev = n.events.get()
        if ev[0] == "offer":
            out.append(ev[1].text)
    return out


def test_every_request_made_while_offline_hears_why(nova):
    for _ in range(3):
        nova.model_failed(OFFLINE, ("anthropic", kd.OFFLINE), asked=True)
    assert spoken(nova) == [OFFLINE + "."] * 3


def test_background_work_failing_offline_says_it_once(nova):
    for _ in range(3):
        nova.model_failed(OFFLINE, ("anthropic", kd.OFFLINE), asked=False)
    assert len(spoken(nova)) <= 1


def test_a_slow_thread_never_brings_back_a_cleared_alarm(nova):
    sent, gate, real = [], threading.Event(), nova._announce
    nova.overlay = SimpleNamespace(alarm=sent.append)

    def slow(message, *rest):
        if message:
            gate.wait(2)                        # preempted between setting the problem and telling the mascot
        real(message, *rest)
    nova._announce = slow
    t = threading.Thread(target=nova.problem, args=("mic", "My microphone stopped working"))
    t.start()
    assert wait_for(lambda: nova._problems)
    nova.problem("mic", None)
    gate.set()
    t.join()
    assert nova._problems == {} and sent[-1] == ""


def test_a_working_brain_clears_what_setup_complained_about(nova):
    nova.problem("setup", "Key not accepted: paste it again")
    rt.TRACKER.succeeded("anthropic", "brain")
    assert nova._problems == {}


@pytest.mark.parametrize("mood,message", [("warn", ""), ("ok", ""), ("red", "No credit: add some")])
def test_setup_turns_nova_red_only_for_what_is_broken(monkeypatch, mood, message):
    sent = []
    monkeypatch.setattr(control, "send", lambda cmd, **kw: sent.append(cmd) or {"ok": True})
    page = SimpleNamespace(fake=False, _prefs=lambda: {"setup": {"speak_problems": True}})
    SetupKeys._problem(page, SimpleNamespace(mood=mood, title="No credit", fix="add some"))
    assert sent[0]["message"] == message
